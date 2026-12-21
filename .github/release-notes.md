## install

### linux / macos (reap)

```sh
# with python user-node support (pick py3.11, py3.12, or py3.13 to match python3)
reap install --bundle -b flow-server -a '*-py3.13.tgz' github.com/khimaros/flow

# without python user-node support (no libpython runtime dependency)
reap install --bundle -b flow-server -a '*-nopy.tgz' github.com/khimaros/flow
```

### manual

download the archive for your platform (`py<ver>` matching `python3 --version`, or `nopy`), verify checksums, and extract:

```sh
sha256sum -c SHA256SUMS --ignore-missing
tar -xzf flow-*-<platform>-<arch>-<variant>.tgz
```

## quick start

```sh
cd flow-*/
cp .env.example .env
$EDITOR .env

# run a workflow from the CLI
./flow-cli --version
./flow-cli ./workflows/uuid-echo.json

# launch the web UI (http://127.0.0.1:3000)
./flow-server
```
