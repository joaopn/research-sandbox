/* from RS (webui/static/app.js): the drawing of the workflow the switches make, and what each setting is good for */
const RESEARCH_FLOW = {
    pad: 6, hGap: 22, vGap: 10, nodeH: 22, analystH: 16, analystGap: 4, checkH: 30,
    youW: 44, sessionW: 104, analystW: 58, resultsW: 58, checkW: 96,
    packages: 3, analystsOne: 3, analystsEach: 2,
};
function researchFlowSvg(sw) {
    const G = RESEARCH_FLOW;
    const esc = (t) => String(t).replace(/&/g, "&amp;").replace(/</g, "&lt;");
    const planner = sw.planner === "on";
    const subagents = sw.subagents === "on";
    const checks = sw.checks === "staged" || sw.checks === "all" || sw.checks === "on";
    const nodes = [], edges = [];
    const node = (part, x, y, w, h, label, sub) => {
        nodes.push(`<g class="rs-flow-node rs-flow-${part}" data-part="${part}">` +
            `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="5"/>` +
            (sub
                ? `<text x="${x + w / 2}" y="${y + h / 2 - 5}" text-anchor="middle" ` +
                  `dominant-baseline="central">${esc(label)}</text>` +
                  `<text class="rs-flow-sub" x="${x + w / 2}" y="${y + h / 2 + 7}" ` +
                  `text-anchor="middle" dominant-baseline="central">${esc(sub)}</text>`
                : `<text x="${x + w / 2}" y="${y + h / 2}" text-anchor="middle" ` +
                  `dominant-baseline="central">${esc(label)}</text>`) + "</g>");
        return { left: x, right: x + w, mid: y + h / 2, cx: x + w / 2, top: y, bottom: y + h };
    };
    const edge = (x1, y1, x2, y2, dashed) => edges.push(
        `<line class="rs-flow-edge${dashed ? " rs-flow-dashed" : ""}" x1="${x1}" y1="${y1}" ` +
        `x2="${x2}" y2="${y2}"/>`);
    const youX = G.pad;
    const sessX = youX + G.youW + G.hGap;
    const anX = sessX + G.sessionW + G.hGap;
    const resX = subagents ? anX + G.analystW + G.hGap : anX;
    const chkX = resX + G.resultsW + G.hGap;
    const width = (checks ? chkX + G.checkW : resX + G.resultsW) + G.pad;
    const k = subagents ? (planner ? G.analystsEach : G.analystsOne) : 0;
    const fan = k ? k * G.analystH + (k - 1) * G.analystGap : 0;
    const rowH = Math.max(G.nodeH, fan, checks ? G.checkH : 0);
    const sessions = [];
    let y = G.pad;
    let planning = null;
    if (planner) {
        planning = node("planning", sessX, y, G.sessionW, G.nodeH, "Planning session");
        sessions.push(planning);
        y += G.nodeH + G.vGap;
    }
    const rows = planner ? G.packages : 1;
    for (let i = 0; i < rows; i++) {
        const mid = y + rowH / 2;
        const s = planner
            ? node("work", sessX, mid - G.nodeH / 2, G.sessionW, G.nodeH, "Work: package " + (i + 1))
            : node("session", sessX, mid - G.nodeH / 2, G.sessionW, G.nodeH, "Session");
        sessions.push(s);
        const res = node("results", resX, mid - G.nodeH / 2, G.resultsW, G.nodeH, "Results");
        if (k) {
            for (let j = 0; j < k; j++) {
                const a = node("analyst", anX, mid - fan / 2 + j * (G.analystH + G.analystGap),
                               G.analystW, G.analystH, "Analyst");
                edge(s.right, s.mid, a.left, a.mid);
                edge(a.right, a.mid, res.left, res.mid);
            }
        } else {
            edge(s.right, s.mid, res.left, res.mid);
        }
        if (checks) {
            const c = node("check", chkX, mid - G.checkH / 2, G.checkW, G.checkH, "Re-run + referee",
                           sw.checks === "all" ? "every result"
                           : sw.checks === "on" ? "raised findings" : "staged findings");
            edge(res.right, res.mid, c.left, c.mid, sw.checks !== "all");
        }
        y += rowH + G.vGap;
    }
    const height = y - G.vGap + G.pad;
    const you = node("you", youX, height / 2 - G.nodeH / 2, G.youW, G.nodeH, "You");
    sessions.forEach((s) => edge(you.right, you.mid, s.left, s.mid));
    // The planning session splits the work: a dashed spine from it down the
    // work sessions' column, drawn under them (the nodes are opaque).
    if (planning) {
        const last = sessions[sessions.length - 1];
        edge(planning.cx, planning.bottom, last.cx, last.top, true);
    }
    return `<svg class="rs-flow" viewBox="0 0 ${width} ${height}" width="${width}" ` +
        `height="${height}" role="img" aria-label="The workflow these settings make" ` +
        `xmlns="http://www.w3.org/2000/svg">${edges.join("")}${nodes.join("")}</svg>`;
}
const RESEARCH_LAB_GOOD_FOR = {
    "off|on": "One line of inquiry the session works through itself, recording its " +
              "findings as it goes and raising the ones that matter; each raised finding " +
              "is re-run and read by a referee while the work goes on. You steer each step.",
    "off|off": "One line of inquiry the session works through itself, recording its " +
               "findings as it goes and raising the ones that matter. Cheapest; nothing " +
               "is checked independently: you are the check.",
    "on|on": "Breadth: analysts work in parallel, each recording its own findings with the " +
             "question it answers and how to re-run it; the session raises the ones that " +
             "matter, and each raised finding is re-run and read by a referee. A sensible " +
             "default.",
    "on|off": "Broad first sweeps: analysts work in parallel and the session raises the " +
              "findings that matter. Fast and cheap per result; nothing is checked " +
              "independently, so raised findings are leads.",
};
const RESEARCH_LAB_PLANNER_GOOD_FOR = {
    off: "One session holds the project at a time; another one opened meanwhile reads " +
         "the record but records nothing until the first gives it back or ends.",
    on: "A planning session splits the work into packages, one work session per package " +
        "in its own tab, all recording into the project's one record (its Research tab). " +
        "Good when a question has become an agenda with independent parts, or more than " +
        "one session's worth of work. It costs you several tabs.",
};
