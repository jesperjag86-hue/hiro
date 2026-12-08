import type { ReactElement } from "react";
import { App } from "./App";
import { RunPage } from "./components/RunPage";
import { RunsPage } from "./components/RunsPage";

/** Which page a path shows. Inside Horizon each board card links to /runs/<task id>.
 *   /runs/<id>  one run, with Store
 *   /runs       the latest runs
 *   anything else: the upload page (PDFs by hand; nothing stored, nothing sent to Horizon)
 */
export function pageFor(pathname: string): ReactElement {
  const run = pathname.match(/^\/runs\/([^/]+)\/?$/);
  if (run) return <RunPage id={decodeURIComponent(run[1])} />;
  if (/^\/runs\/?$/.test(pathname)) return <RunsPage />;
  return <App />;
}
