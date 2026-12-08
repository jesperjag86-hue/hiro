// Who is working on the page. HIRO has no login, so the name is typed once at the top of
// the page and kept in this browser; a link from Horizon carries ?demo_user=<email>, which
// fills it in. It is sent as "by" with every change (corrections, Store, the premium index,
// letters), so HIRO's database records who did what.

const KEY = "hiro-editor-name";

export function editorName(): string {
  try {
    return localStorage.getItem(KEY) ?? "";
  } catch {
    return "";
  }
}

export function setEditorName(name: string): void {
  try {
    if (name.trim()) localStorage.setItem(KEY, name.trim());
    else localStorage.removeItem(KEY);
  } catch {
    // private window: the name lasts as long as the page
  }
  window.dispatchEvent(new Event("hiro-editor-name"));
}

/** Takes the name from a link from Horizon (?demo_user=...), once. */
export function nameFromLink(search: string = window.location.search): void {
  const user = new URLSearchParams(search).get("demo_user");
  if (user && !editorName()) setEditorName(user);
}
