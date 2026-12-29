// Runs at build time. core/pages.py fills in the %TOKENS%.
import { writeFileSync } from "node:fs";
import { renderToString } from "react-dom/server";
import { set } from "./store";
import { Site } from "./site";

set({ page: { component: "Landing", url: "/", props: { trial: "%TRIAL%" }, shell: { site: "%SITE%", root: "%ROOT%", contact: "%CONTACT%", org: null } } });
writeFileSync(new URL("../../core/static/dist/landing.html", import.meta.url), renderToString(<Site />));
