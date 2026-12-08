import { useRef, useState, type DragEvent } from "react";
import { formatBytes } from "../format";

interface Props {
  maxBytes: number;
  onFiles: (files: File[]) => void;
  onRejected: (messages: string[]) => void;
}

function isPdf(file: File): boolean {
  return file.type === "application/pdf" || file.name.toLowerCase().endsWith(".pdf");
}

/** Drag & drop or click to choose PDFs; non-PDFs and too-large files are rejected here. */
export function DropZone({ maxBytes, onFiles, onRejected }: Props) {
  const input = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);

  function accept(list: FileList | null) {
    const files = Array.from(list ?? []);
    const rejected: string[] = [];
    const accepted = files.filter((file) => {
      if (!isPdf(file)) {
        rejected.push(`${file.name}: not a PDF`);
        return false;
      }
      if (file.size > maxBytes) {
        rejected.push(`${file.name}: larger than ${formatBytes(maxBytes)}`);
        return false;
      }
      return true;
    });
    if (rejected.length) onRejected(rejected);
    if (accepted.length) onFiles(accepted);
  }

  function onDrop(event: DragEvent) {
    event.preventDefault();
    setDragging(false);
    accept(event.dataTransfer.files);
  }

  return (
    <div
      className={`dropzone${dragging ? " dragging" : ""}`}
      role="button"
      tabIndex={0}
      aria-label="Upload invoice PDFs"
      onClick={() => input.current?.click()}
      onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && input.current?.click()}
      onDragOver={(e) => {
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={onDrop}
    >
      <p className="dropzone-title">Drop invoice PDFs here</p>
      <p className="muted">or click to choose files (PDF, up to {formatBytes(maxBytes)})</p>
      <input
        ref={input}
        data-testid="file-input"
        type="file"
        accept="application/pdf,.pdf"
        multiple
        hidden
        onChange={(e) => {
          accept(e.target.files);
          e.target.value = "";
        }}
      />
    </div>
  );
}
