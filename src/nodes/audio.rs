// wav conditioning: resample, downmix and trim a reference clip so it matches
// what a tts backend expects.
//
// THIS EXISTS BECAUSE THE FAILURE IT PREVENTS IS SILENT. qwen3-tts wants a
// 24khz reference and rejects other rates with an "empty audio" 500 that names
// no cause; hand it a long clip at the right rate and it answers 200 with a
// fraction of a second of nothing. neither is reported as a bad reference, so a
// caller cannot tell a broken model from a mis-shaped wav.
//
// pcm16 only, which is what every recorder and tts endpoint here produces.
// carrying a decoder for compressed audio would mean a dependency, and a
// reference clip that is not pcm has to be converted before it gets this far.

use crate::node::{DataType, InputSpec, Node, NodeContext, OutputSpec, UIComponent};
use crate::value::{FileValue, Value};
use anyhow::{anyhow, Result};
use async_trait::async_trait;
use std::collections::BTreeMap;

const ASSET_DIR: &str = "generated_assets";
// the rate qwen3-tts conditions on. wrong rate is an "empty audio" 500.
const DEFAULT_SAMPLE_RATE: i64 = 24000;
const DEFAULT_CHANNELS: i64 = 1;
// half-width of the lanczos kernel: wide enough to hold the passband flat,
// narrow enough that resampling a clip stays instant.
const LANCZOS_A: i64 = 3;
const WAV_HEADER_LEN: usize = 44;
const PCM16_MAX: f32 = 32767.0;

/// A decoded pcm16 wav: interleaved samples, normalised to f32.
struct Pcm {
    rate: u32,
    channels: u16,
    samples: Vec<f32>,
}

/// Read the `fmt ` and `data` chunks of a pcm16 wav, skipping any others.
///
/// Chunks are WALKED rather than assumed at fixed offsets: a recorder that
/// writes LIST/INFO metadata ahead of `data` is perfectly legal, and reading
/// from byte 44 would decode that metadata as audio.
fn decode(bytes: &[u8]) -> Result<Pcm> {
    if bytes.len() < 12 || &bytes[0..4] != b"RIFF" || &bytes[8..12] != b"WAVE" {
        return Err(anyhow!("not a RIFF/WAVE file"));
    }
    let (mut channels, mut rate, mut bits) = (0u16, 0u32, 0u16);
    let mut data: Option<&[u8]> = None;
    let mut at = 12;
    while at + 8 <= bytes.len() {
        let id = &bytes[at..at + 4];
        let len = u32::from_le_bytes(bytes[at + 4..at + 8].try_into()?) as usize;
        let body = &bytes[at + 8..bytes.len().min(at + 8 + len)];
        if id == b"fmt " && body.len() >= 16 {
            channels = u16::from_le_bytes(body[2..4].try_into()?);
            rate = u32::from_le_bytes(body[4..8].try_into()?);
            bits = u16::from_le_bytes(body[14..16].try_into()?);
        } else if id == b"data" {
            data = Some(body);
        }
        at += 8 + len + (len & 1);
    }
    let data = data.ok_or_else(|| anyhow!("wav has no data chunk"))?;
    if bits != 16 {
        return Err(anyhow!("only 16-bit pcm wav is supported, got {bits}-bit"));
    }
    if channels == 0 || rate == 0 {
        return Err(anyhow!("wav header declares no channels or rate"));
    }
    let samples = data
        .chunks_exact(2)
        .map(|b| i16::from_le_bytes([b[0], b[1]]) as f32 / PCM16_MAX)
        .collect();
    Ok(Pcm {
        rate,
        channels,
        samples,
    })
}

fn encode(pcm: &Pcm) -> Vec<u8> {
    let bytes_per_frame = 2 * pcm.channels as u32;
    let data_len = (pcm.samples.len() * 2) as u32;
    let mut out = Vec::with_capacity(WAV_HEADER_LEN + data_len as usize);
    out.extend(b"RIFF");
    out.extend((36 + data_len).to_le_bytes());
    out.extend(b"WAVEfmt ");
    out.extend(16u32.to_le_bytes());
    out.extend(1u16.to_le_bytes());
    out.extend(pcm.channels.to_le_bytes());
    out.extend(pcm.rate.to_le_bytes());
    out.extend((pcm.rate * bytes_per_frame).to_le_bytes());
    out.extend((bytes_per_frame as u16).to_le_bytes());
    out.extend(16u16.to_le_bytes());
    out.extend(b"data");
    out.extend(data_len.to_le_bytes());
    for s in &pcm.samples {
        out.extend(((s.clamp(-1.0, 1.0) * PCM16_MAX) as i16).to_le_bytes());
    }
    out
}

fn sinc(x: f32) -> f32 {
    match x.abs() < 1e-6 {
        true => 1.0,
        false => (std::f32::consts::PI * x).sin() / (std::f32::consts::PI * x),
    }
}

/// Lanczos resample of one channel.
///
/// The kernel is WIDENED when downsampling (`scale`), which is what keeps the
/// old nyquist out of the new band. Interpolating without it would alias the
/// top octave down into the speech range -- audible as a metallic tone, and on
/// a cloning reference it corrupts the speaker embedding rather than the sound.
fn resample(input: &[f32], from: u32, to: u32) -> Vec<f32> {
    if from == to || input.is_empty() {
        return input.to_vec();
    }
    let ratio = to as f32 / from as f32;
    let scale = ratio.min(1.0);
    let width = (LANCZOS_A as f32 / scale).ceil() as i64;
    let out_len = (input.len() as f32 * ratio).round() as usize;
    let mut out = Vec::with_capacity(out_len);
    for i in 0..out_len {
        let center = i as f32 / ratio;
        let first = center.floor() as i64 - width + 1;
        let (mut acc, mut weight) = (0.0, 0.0);
        for j in first..=first + 2 * width {
            if j < 0 || j as usize >= input.len() {
                continue;
            }
            let dx = (center - j as f32) * scale;
            if dx.abs() >= LANCZOS_A as f32 {
                continue;
            }
            let w = sinc(dx) * sinc(dx / LANCZOS_A as f32);
            acc += input[j as usize] * w;
            weight += w;
        }
        out.push(match weight.abs() < 1e-6 {
            true => 0.0,
            false => acc / weight,
        });
    }
    out
}

/// Split interleaved samples into per-channel planes, downmixing to `want`.
fn remix(pcm: &Pcm, want: u16) -> Vec<Vec<f32>> {
    let have = pcm.channels as usize;
    if want == 1 && have > 1 {
        let mixed = pcm
            .samples
            .chunks(have)
            .map(|f| f.iter().sum::<f32>() / have as f32)
            .collect();
        return vec![mixed];
    }
    (0..have)
        .map(|c| pcm.samples.iter().skip(c).step_by(have).copied().collect())
        .collect()
}

fn convert(pcm: &Pcm, rate: u32, channels: u16, max_seconds: f64) -> Pcm {
    let planes = remix(pcm, channels);
    let planes: Vec<Vec<f32>> = planes
        .iter()
        .map(|p| resample(p, pcm.rate, rate))
        .collect();
    let mut frames = planes.first().map_or(0, |p| p.len());
    if max_seconds > 0.0 {
        frames = frames.min((max_seconds * rate as f64) as usize);
    }
    let mut samples = Vec::with_capacity(frames * planes.len());
    for i in 0..frames {
        for p in &planes {
            samples.push(p[i]);
        }
    }
    Pcm {
        rate,
        channels: planes.len() as u16,
        samples,
    }
}

#[derive(Default)]
pub struct AudioConvertNode;

#[async_trait]
impl Node for AudioConvertNode {
    fn name(&self) -> &str {
        "AudioConvert"
    }

    fn title(&self) -> &str {
        "Audio Convert"
    }

    fn category(&self) -> &str {
        "Data"
    }

    fn description(&self) -> &str {
        "resample, downmix and trim a wav to what a tts or asr backend expects"
    }

    fn inputs(&self) -> Vec<InputSpec> {
        vec![
            InputSpec {
                name: "audio".to_string(),
                r#type: DataType::File,
                ui_component: UIComponent::Auto {},
                default: None,
                required: true,
                description: Some("wav file to convert (16-bit pcm)".to_string()),
                ..Default::default()
            },
            InputSpec {
                name: "sample_rate".to_string(),
                r#type: DataType::Integer,
                ui_component: UIComponent::Auto {},
                default: Some(Value::Integer(DEFAULT_SAMPLE_RATE)),
                required: false,
                description: Some("target sample rate in hz (0 keeps the source rate)".to_string()),
                ..Default::default()
            },
            InputSpec {
                name: "channels".to_string(),
                r#type: DataType::Integer,
                ui_component: UIComponent::Auto {},
                default: Some(Value::Integer(DEFAULT_CHANNELS)),
                required: false,
                description: Some("target channel count (0 keeps the source layout)".to_string()),
                ..Default::default()
            },
            InputSpec {
                name: "max_seconds".to_string(),
                r#type: DataType::Float,
                ui_component: UIComponent::Auto {},
                default: None,
                required: false,
                description: Some("trim to at most this many seconds (0 keeps it all)".to_string()),
                ..Default::default()
            },
        ]
    }

    fn outputs(&self) -> Vec<OutputSpec> {
        vec![
            OutputSpec {
                name: "audio".to_string(),
                r#type: DataType::File,
                description: Some("converted wav file".to_string()),
            },
            OutputSpec {
                name: "sample_rate".to_string(),
                r#type: DataType::Integer,
                description: Some("sample rate of the converted file".to_string()),
            },
            OutputSpec {
                name: "duration".to_string(),
                r#type: DataType::Float,
                description: Some("duration of the converted file in seconds".to_string()),
            },
        ]
    }

    async fn execute(
        &self,
        inputs: BTreeMap<String, Value>,
        _ctx: NodeContext,
    ) -> Result<BTreeMap<String, Value>> {
        let path = match inputs.get("audio") {
            Some(Value::File(f)) => f.path.clone(),
            Some(v) => v
                .as_str()
                .map(str::to_string)
                .ok_or_else(|| anyhow!("audio input is not a file"))?,
            None => return Err(anyhow!("no audio input provided")),
        };

        let pcm = decode(&std::fs::read(&path)?)
            .map_err(|e| anyhow!("failed to read '{path}': {e}"))?;
        let rate = match inputs.get("sample_rate").and_then(|v| v.as_i64()) {
            Some(0) | None => pcm.rate,
            Some(r) => r as u32,
        };
        let channels = match inputs.get("channels").and_then(|v| v.as_i64()) {
            Some(0) | None => pcm.channels,
            Some(c) => c as u16,
        };
        let max_seconds = inputs
            .get("max_seconds")
            .and_then(|v| v.as_f64())
            .unwrap_or(0.0);

        let out = convert(&pcm, rate, channels, max_seconds);
        let frames = out.samples.len() / out.channels.max(1) as usize;
        let duration = frames as f64 / out.rate as f64;

        let filename = format!("audio_convert_{}.wav", uuid::Uuid::new_v4());
        std::fs::create_dir_all(ASSET_DIR)?;
        let out_path = std::path::Path::new(ASSET_DIR).join(&filename);
        std::fs::write(&out_path, encode(&out))?;

        let mut outputs = BTreeMap::new();
        outputs.insert(
            "audio".to_string(),
            Value::File(FileValue {
                path: out_path.to_string_lossy().to_string(),
                url: format!("/api/assets/{filename}"),
                mime_type: "audio/wav".to_string(),
            }),
        );
        outputs.insert("sample_rate".to_string(), Value::Integer(out.rate as i64));
        outputs.insert("duration".to_string(), Value::Float(duration));
        Ok(outputs)
    }
}
