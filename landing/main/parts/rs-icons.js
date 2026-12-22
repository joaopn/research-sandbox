/* from RS (webui/static/app.js); icon geometry from Lucide, ISC License */
const NAV_ICON_SVG = (() => {
    const svg = (body) =>
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"' +
        ' stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"' +
        ' xmlns="http://www.w3.org/2000/svg">' + body + '</svg>';
    return {
        newProject: svg(
            '<path d="M12 10v6"/><path d="M9 13h6"/>' +
            '<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/>'),
        search: svg('<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>'),
        services: svg(
            '<polygon points="12 2 2 7 12 12 22 7 12 2"/>' +
            '<polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/>'),
        host: svg(
            '<rect width="20" height="8" x="2" y="2" rx="2" ry="2"/>' +
            '<rect width="20" height="8" x="2" y="14" rx="2" ry="2"/>' +
            '<line x1="6" x2="6.01" y1="6" y2="6"/><line x1="6" x2="6.01" y1="18" y2="18"/>'),
        settings: svg(
            '<line x1="21" x2="14" y1="4" y2="4"/><line x1="10" x2="3" y1="4" y2="4"/>' +
            '<line x1="21" x2="12" y1="12" y2="12"/><line x1="8" x2="3" y1="12" y2="12"/>' +
            '<line x1="21" x2="16" y1="20" y2="20"/><line x1="12" x2="3" y1="20" y2="20"/>' +
            '<line x1="14" x2="14" y1="2" y2="6"/><line x1="8" x2="8" y1="10" y2="14"/>' +
            '<line x1="16" x2="16" y1="18" y2="22"/>'),
        lock: svg(
            '<rect width="18" height="11" x="3" y="11" rx="2" ry="2"/>' +
            '<path d="M7 11V7a5 5 0 0 1 10 0v4"/>'),
        // The Settings → Sidebar service entries (Search has its own above).
        gitea: svg(
            '<line x1="6" x2="6" y1="3" y2="15"/><circle cx="18" cy="6" r="3"/>' +
            '<circle cx="6" cy="18" r="3"/><path d="M18 9a9 9 0 0 1-9 9"/>'),
        aldine: svg(
            '<path d="M12 20h9"/>' +
            '<path d="M16.376 3.622a1 1 0 0 1 3.002 3.002L7.368 18.635a2 2 0 0 1-.855.506l-2.872.838a.5.5 0 0 1-.62-.62l.838-2.872a2 2 0 0 1 .506-.854z"/>'),
        research: svg(
            '<path d="M10 2v7.527a2 2 0 0 1-.211.896L4.72 20.55a1 1 0 0 0 .9 1.45h12.76a1 1 0 0 0 .9-1.45l-5.069-10.127A2 2 0 0 1 14 9.527V2"/>' +
            '<path d="M8.5 2h7"/><path d="M7 16h10"/>'),
        reviews: svg(
            '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/>' +
            '<path d="m9 12 2 2 4-4"/>'),
    };
})();
