import React, { useMemo, useRef, useState } from "react";
import type { Node, Edge } from "reactflow";
import { useDynamicOptions } from "../hooks/useDynamicOptions";
import { DynamicOptionsPopup } from "./DynamicOptionsPopup";
import type { DynamicSelectInputSpec } from "../types";

interface DynamicSelectControlProps {
  input: DynamicSelectInputSpec;
  nodeId: string;
  workflowName: string | null;
  allNodeData: Record<string, unknown>;
  onChange: (field: string, value: unknown) => void;
  disabled: boolean;
  value: string;
  onFocus: () => void;
  getNodes: () => Node[];
  getEdges: () => Edge[];
  envBadge?: { visible: boolean; active: boolean; envVar?: string };
  placeholder?: string;
}

export const DynamicSelectControl: React.FC<DynamicSelectControlProps> = ({
  input,
  nodeId,
  workflowName,
  allNodeData,
  onChange,
  disabled,
  value,
  onFocus,
  getNodes,
  getEdges,
  envBadge,
  placeholder,
}) => {
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement | null>(null);

  const { options, loading, error, fetchOptions } = useDynamicOptions({
    workflowName,
    nodeId,
    inputName: input.name,
    dependsOn: input.ui_component.DynamicSelect.depends_on,
    allNodeData,
    getNodes,
    getEdges,
  });

  const selectedSet = useMemo(
    () => new Set(value ? [value] : []),
    [value],
  );

  const handleToggleOpen = () => {
    setOpen((prev) => {
      const next = !prev;
      if (next && options.length === 0 && !loading && !error) {
        fetchOptions();
      }
      return next;
    });
  };

  const handlePick = (optValue: string) => {
    onChange(input.name, optValue);
  };

  const triggerText = value || placeholder || "";
  const isPlaceholder = !value;

  return (
    <div
      style={{
        display: "flex",
        gap: "8px",
        alignItems: "center",
        width: "100%",
        minWidth: 0,
      }}
      onFocus={onFocus}
    >
      <button
        ref={triggerRef}
        type="button"
        className="nodrag"
        disabled={disabled}
        onClick={handleToggleOpen}
        title={
          envBadge?.active
            ? `Default from environment variable ${envBadge.envVar}`
            : value || undefined
        }
        style={{
          flex: 1,
          minWidth: 0,
          padding: "6px 8px",
          boxSizing: "border-box",
          fontFamily: "monospace",
          fontSize: "12px",
          textAlign: "left",
          display: "flex",
          alignItems: "center",
          gap: "6px",
          cursor: disabled ? "default" : "pointer",
          overflow: "hidden",
          background: "var(--input-bg)",
          color: isPlaceholder ? "var(--type-any)" : "var(--input-text)",
          border: "1px solid var(--input-border)",
          borderRadius: "3px",
        }}
      >
        <span
          style={{
            flex: 1,
            minWidth: 0,
            overflow: "hidden",
            textOverflow: "ellipsis",
            whiteSpace: "nowrap",
          }}
        >
          {triggerText || "select..."}
        </span>
        {value && !disabled && (
          <span
            role="button"
            aria-label="clear"
            title="clear"
            onClick={(e) => {
              e.stopPropagation();
              onChange(input.name, "");
            }}
            style={{
              flexShrink: 0,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              width: 14,
              height: 14,
              borderRadius: "50%",
              opacity: 0.5,
              cursor: "pointer",
            }}
            onMouseEnter={(e) => (e.currentTarget.style.opacity = "1")}
            onMouseLeave={(e) => (e.currentTarget.style.opacity = "0.5")}
          >
            <svg
              xmlns="http://www.w3.org/2000/svg"
              width="10"
              height="10"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.5"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <path d="M18 6 6 18" />
              <path d="m6 6 12 12" />
            </svg>
          </span>
        )}
        <svg
          xmlns="http://www.w3.org/2000/svg"
          width="10"
          height="10"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
          style={{
            flexShrink: 0,
            transform: open ? "rotate(180deg)" : undefined,
            transition: "transform 0.1s",
          }}
        >
          <path d="m6 9 6 6 6-6" />
        </svg>
        {envBadge?.visible && (
          <span
            style={{
              flexShrink: 0,
              fontSize: "9px",
              fontWeight: "bold",
              padding: "2px 5px",
              borderRadius: "3px",
              background: "#4a90e2",
              color: "white",
              letterSpacing: "0.5px",
              opacity: envBadge.active ? 1 : 0.35,
            }}
          >
            ENV
          </span>
        )}
      </button>

      <button
        className="nodrag toolbar-btn"
        onClick={fetchOptions}
        disabled={loading || disabled}
        title={error ?? "refresh options"}
        style={{
          padding: "6px 8px",
          display: "flex",
          alignItems: "center",
          gap: "4px",
        }}
      >
        <svg
          xmlns="http://www.w3.org/2000/svg"
          width="14"
          height="14"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
          className={`lucide lucide-refresh-ccw ${loading ? "spin" : ""}`}
        >
          <path d="M21 12a9 9 0 1 1-9-9c2.52 0 4.93 1 6.74 2.74L21 8" />
          <path d="M17 2v6h6" />
        </svg>
      </button>

      <DynamicOptionsPopup
        open={open}
        onClose={() => setOpen(false)}
        triggerRef={triggerRef}
        options={options}
        loading={loading}
        error={error}
        mode="single"
        selectedValues={selectedSet}
        onPick={handlePick}
        onAcceptSearchText={(text) => onChange(input.name, text)}
      />
    </div>
  );
};
