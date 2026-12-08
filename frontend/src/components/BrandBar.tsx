import { useEffect, useState } from "react";
import { editorName, nameFromLink, setEditorName } from "../editor";

/** "Your name": HIRO has no login; the name goes with every change (see editor.ts). */
export function EditorName() {
  const [name, setName] = useState(() => {
    nameFromLink();
    return editorName();
  });
  useEffect(() => {
    const update = () => setName(editorName());
    window.addEventListener("hiro-editor-name", update);
    return () => window.removeEventListener("hiro-editor-name", update);
  }, []);
  return (
    <label className="editor-name">
      <span>Your name</span>
      <input
        value={name}
        placeholder="who is working"
        onChange={(e) => setName(e.target.value)}
        onBlur={() => setEditorName(name)}
        aria-label="Your name"
      />
    </label>
  );
}

/** The header of the run pages: brand, app name, back to Horizon's board. */
export function BrandBar({ brand, horizonUrl }: { brand: string; horizonUrl?: string | null }) {
  return (
    <header className="brand-bar">
      <div className="brand-inner">
        <a className="brand-name brand-home" href="/runs">
          {brand}
        </a>
        <span className="brand-divider" aria-hidden="true" />
        <span className="brand-app">Invoice reader</span>
        <EditorName />
        {horizonUrl && (
          <nav className="brand-user" aria-label="Horizon">
            <a href={horizonUrl}>← Horizon</a>
          </nav>
        )}
      </div>
    </header>
  );
}
