const state = {
  currentPath: "",
  loadSeq: 0,
  photos: [],
  lightboxIndex: -1,
  showHidden: false,
};

const ICON_CHEVRON =
  '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="9 6 15 12 9 18" /></svg>';
const ICON_FOLDER =
  '<svg width="34" height="34" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"><path d="M3 6a2 2 0 0 1 2-2h4l2 3h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z" /></svg>';
const ICON_IMMICH_BADGE =
  '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10" /><polyline points="16 9 10.5 15 8 12.5" /></svg>';
const ICON_TRASH =
  '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6M10 11v5M14 11v5" /></svg>';
const ICON_PLAY =
  '<svg width="20" height="20" viewBox="0 0 24 24" fill="currentColor"><circle cx="12" cy="12" r="11" fill="rgba(0,0,0,0.45)" /><path d="M10 8.5v7l6-3.5-6-3.5Z" fill="white" /></svg>';

const treeEl = document.getElementById("tree");
const gridEl = document.getElementById("grid");
const breadcrumbEl = document.getElementById("breadcrumb");
const titleEl = document.getElementById("folder-title");
const metaEl = document.getElementById("folder-meta");
const cardsEl = document.getElementById("cards");
const mainEl = document.getElementById("main");
const emptyMsgEl = document.getElementById("empty-msg");
const refreshBtn = document.getElementById("refresh-btn");

const lightboxEl = document.getElementById("lightbox");
const lbImg = document.getElementById("lb-img");
const lbVideo = document.getElementById("lb-video");
const lbCaption = document.getElementById("lb-caption");

document.getElementById("lb-close").addEventListener("click", closeLightbox);
document.getElementById("lb-prev").addEventListener("click", () => moveLightbox(-1));
document.getElementById("lb-next").addEventListener("click", () => moveLightbox(1));
lightboxEl.addEventListener("click", (e) => {
  if (e.target === lightboxEl) closeLightbox();
});
document.addEventListener("keydown", (e) => {
  if (lightboxEl.classList.contains("hidden")) return;
  if (e.key === "Escape") closeLightbox();
  if (e.key === "ArrowLeft") moveLightbox(-1);
  if (e.key === "ArrowRight") moveLightbox(1);
  if (e.key === "Delete") deletePhoto(state.photos[state.lightboxIndex]);
});
const lbDelete = document.getElementById("lb-delete");
lbDelete.innerHTML = ICON_TRASH;
lbDelete.addEventListener("click", () => deletePhoto(state.photos[state.lightboxIndex]));

const copyNameBtn = document.getElementById("copy-name-btn");
copyNameBtn.addEventListener("click", async () => {
  const name = state.currentPath.split("/").pop();
  try {
    await navigator.clipboard.writeText(name);
    copyNameBtn.textContent = "Copiato \u2713";
    setTimeout(() => (copyNameBtn.textContent = "Copia nome"), 2000);
  } catch (err) {
    prompt("Copia il nome con Ctrl+C:", name);
  }
});

const showHiddenCheckbox = document.getElementById("show-hidden-checkbox");
showHiddenCheckbox.addEventListener("change", () => {
  state.showHidden = showHiddenCheckbox.checked;
  reloadAll();
});

const immichStatusEl = document.getElementById("immich-status");

async function loadImmichStatus() {
  try {
    const status = await fetchJSON("/api/immich/status");
    if (!status.configured) {
      immichStatusEl.classList.add("hidden");
      return;
    }
    immichStatusEl.classList.remove("hidden");
    if (status.ok) {
      immichStatusEl.textContent = `Immich: ${status.albumCount} album trovati`;
      immichStatusEl.className = "immich-ok";
    } else if (!status.checked) {
      // Il controllo in background non ha ancora risposto: non e' un
      // errore, e' solo in corso. Senza questo caso si vedeva per
      // qualche secondo un falso "errore sconosciuto" ad ogni avvio.
      immichStatusEl.textContent = "Immich: verifica in corso...";
      immichStatusEl.className = "";
    } else {
      immichStatusEl.textContent = `Immich: ${status.error || "errore sconosciuto"}`;
      immichStatusEl.className = "immich-error";
    }
  } catch (err) {
    // Non e' grave se questa chiamata fallisce: i badge restano quelli
    // che c'erano, la navigazione delle foto non dipende da questo.
  }
}

const precacheStatusEl = document.getElementById("precache-status");

async function pollPrecacheStatus() {
  try {
    const status = await fetchJSON("/api/precache/status");
    if (status.running && status.total > 0) {
      precacheStatusEl.classList.remove("hidden");
      precacheStatusEl.textContent = `Creo le miniature mancanti: ${status.done} di ${status.total}` +
        (status.paused ? " (in pausa mentre sfogli)" : "");
    } else {
      precacheStatusEl.classList.add("hidden");
    }
  } catch (err) {
    // Non e' grave se questa chiamata fallisce: la navigazione delle
    // foto non dipende da questo, e' solo un indicatore di progresso.
  }
}
setInterval(pollPrecacheStatus, 2000);

const indexStatusEl = document.getElementById("index-status");
let wasIndexing = false;

async function pollIndexStatus() {
  try {
    const status = await fetchJSON("/api/index/status");
    refreshBtn.classList.toggle("spinning", status.running);
    if (status.running) {
      wasIndexing = true;
      indexStatusEl.classList.remove("hidden");
      indexStatusEl.textContent = "Leggo il NAS in sottofondo, puoi continuare a sfogliare.";
    } else {
      indexStatusEl.classList.add("hidden");
      if (wasIndexing) {
        wasIndexing = false;
        loadImmichStatus();
        await reloadAll();
      }
    }
  } catch (err) {
    // Non e' grave se questa chiamata fallisce: e' solo un indicatore.
  }
}
setInterval(pollIndexStatus, 2000);

refreshBtn.addEventListener("click", async () => {
  try {
    await postJSON("/api/reindex", {});
    // Gli album arrivano in pochi secondi, la lettura del NAS puo' durare molto
    // di piu': la spunta di Immich non deve aspettarla.
    setTimeout(() => {
      loadImmichStatus();
      reloadAll();
    }, 4000);
    await pollIndexStatus();
  } catch (err) {
    alert(`Aggiornamento non riuscito: ${err.message}`);
  }
});

async function fetchJSON(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`Errore ${res.status}`);
  return res.json();
}

async function fetchTree(path) {
  const qs = state.showHidden ? "&showHidden=1" : "";
  return fetchJSON(`/api/tree?path=${encodeURIComponent(path)}${qs}`);
}

async function postJSON(url, body) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `Errore ${res.status}`);
  return data;
}

// ---- nomi delle cartelle ----

const MONTHS = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno",
  "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre"];

// Separa la data dal resto del nome, solo per mostrarla meglio: sul NAS il
// nome non cambia. "Pic nic 03-04-2026" -> "Pic nic" + "3 aprile 2026".
function splitName(name) {
  const copy = (name.match(/\s*\(\d+\)$/) || [""])[0];
  const base = name.slice(0, name.length - copy.length);
  const patterns = [
    [/(\d{1,2})[-._ ](\d{1,2})[-._ ]((?:19|20)\d\d)$/, (m) =>
      +m[1] >= 1 && +m[1] <= 31 && MONTHS[+m[2] - 1] ? `${+m[1]} ${MONTHS[+m[2] - 1]} ${m[3]}` : null],
    [new RegExp(`(${MONTHS.join("|")})\\s+((?:19|20)\\d\\d)$`, "i"), (m) => `${m[1].toLowerCase()} ${m[2]}`],
    [/\b((?:19|20)\d\d)$/, (m) => m[1]],
  ];
  for (const [regex, format] of patterns) {
    const match = base.match(regex);
    if (!match) continue;
    const date = format(match);
    const title = base.slice(0, match.index).replace(/[\s\-_,]+$/, "");
    if (date && title) return { title: title + copy, date };
  }
  return { title: name, date: "" };
}

function plural(n, one, many) {
  return `${n.toLocaleString("it-IT")} ${n === 1 ? one : many}`;
}

function element(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined) el.textContent = text;
  return el;
}

function immichBadge() {
  const badge = element("span", "immich-badge");
  badge.title = "Già caricata su Immich";
  badge.innerHTML = ICON_IMMICH_BADGE;
  return badge;
}

// ---- menu "..." di una cartella ----

const menuEl = document.getElementById("folder-menu");
let menuFolder = null;

function openMenu(folder, button) {
  menuFolder = folder;
  menuEl.querySelector('[data-action="hide"]').textContent = folder.hidden ? "Mostra" : "Nascondi";
  menuEl.classList.remove("hidden");
  const box = button.getBoundingClientRect();
  menuEl.style.left = `${box.left}px`;
  menuEl.style.top = `${Math.min(box.bottom + 4, window.innerHeight - menuEl.offsetHeight - 8)}px`;
}

menuEl.addEventListener("click", (e) => {
  const action = e.target.dataset.action;
  if (!action) return;
  menuEl.classList.add("hidden");
  if (action === "rename") renameFolder(menuFolder);
  if (action === "move") openMoveModal(menuFolder);
  if (action === "hide") toggleHideFolder(menuFolder);
  if (action === "delete") openDeleteModal(menuFolder);
});
document.addEventListener("click", (e) => {
  if (!menuEl.contains(e.target)) menuEl.classList.add("hidden");
});
treeEl.addEventListener("scroll", () => menuEl.classList.add("hidden"));

// ---- albero cartelle ----

// Cartelle aperte: cosi' ricaricare l'albero non richiude tutto.
const expandedPaths = new Set();
// Nodi dell'albero principale, per percorso.
let treeNodes = new Map();

async function makeFolderNode(folder, container, options) {
  const isMain = !options.onSelect;
  const node = element("div", "tree-node");
  const row = element("div", "tree-row");

  const toggle = element("span", "toggle");
  if (folder.hasChildren) toggle.innerHTML = ICON_CHEVRON;
  row.appendChild(toggle);

  const { title, date } = splitName(folder.name);
  const label = element("span", "folder-label");
  label.title = folder.name;
  if (folder.hidden) label.classList.add("is-hidden-folder");
  label.appendChild(element("span", "folder-name", title));
  if (date) label.appendChild(element("span", "folder-date", date));
  row.appendChild(label);

  if (folder.inImmich) row.appendChild(immichBadge());
  if (folder.photoCount > 0) {
    const count = element("span", "photo-count", folder.photoCount);
    count.title = `${folder.photoCount} foto in questa cartella`;
    row.appendChild(count);
  }

  if (isMain) {
    const more = element("button", "more-btn", "⋯");
    more.title = "Rinomina, sposta, nascondi, elimina";
    more.addEventListener("click", (e) => {
      e.stopPropagation();
      openMenu(folder, more);
    });
    row.appendChild(more);
  }
  node.appendChild(row);

  const childrenEl = element("div", "tree-children hidden");
  node.appendChild(childrenEl);
  container.appendChild(node);

  let loading = null;

  async function expand() {
    if (!folder.hasChildren) return;
    if (isMain) expandedPaths.add(folder.path);
    childrenEl.classList.remove("hidden");
    toggle.classList.add("expanded");
    if (!loading) {
      loading = fetchTree(folder.path).then((children) =>
        Promise.all(children.map((child) => makeFolderNode(child, childrenEl, options))));
    }
    await loading;
  }

  function collapse() {
    expandedPaths.delete(folder.path);
    childrenEl.classList.add("hidden");
    toggle.classList.remove("expanded");
  }

  toggle.addEventListener("click", (e) => {
    e.stopPropagation();
    if (childrenEl.classList.contains("hidden")) expand(); else collapse();
  });

  row.addEventListener("click", () => {
    if (isMain) {
      openFolder(folder.path);
    } else {
      options.rootEl.querySelectorAll(".tree-row.selected").forEach((el) => el.classList.remove("selected"));
      row.classList.add("selected");
      options.onSelect(folder);
    }
    expand();
  });

  if (isMain) {
    treeNodes.set(folder.path, { row, expand });
    if (folder.path === state.currentPath) row.classList.add("selected");
    if (expandedPaths.has(folder.path)) await expand();
  }
}

async function loadTreeRoot() {
  const scroll = treeEl.scrollTop;
  const roots = await fetchTree("");
  treeEl.innerHTML = "";
  treeNodes = new Map();
  await Promise.all(roots.map((folder) => makeFolderNode(folder, treeEl, {})));
  treeEl.scrollTop = scroll;
}

// Apre nell'albero le cartelle che portano a quella mostrata.
async function revealInTree(path) {
  const parts = path ? path.split("/") : [];
  for (let i = 1; i < parts.length; i++) {
    const node = treeNodes.get(parts.slice(0, i).join("/"));
    if (node) await node.expand();
  }
  treeEl.querySelectorAll(".tree-row.selected").forEach((el) => el.classList.remove("selected"));
  const current = treeNodes.get(path);
  if (current) {
    current.row.classList.add("selected");
    current.row.scrollIntoView({ block: "nearest" });
    await current.expand();
  }
}

// ---- ricerca cartelle ----

const searchInput = document.getElementById("search-input");
const searchResultsEl = document.getElementById("search-results");
let searchSeq = 0;
let searchTimer = null;

async function runSearch() {
  const query = searchInput.value.trim();
  const seq = ++searchSeq;
  searchResultsEl.classList.toggle("hidden", !query);
  treeEl.classList.toggle("hidden", !!query);
  if (!query) {
    // Si torna all'albero, sulla cartella che si stava guardando.
    treeNodes.get(state.currentPath)?.row.scrollIntoView({ block: "nearest" });
    return;
  }
  const hidden = state.showHidden ? "&showHidden=1" : "";
  let found;
  try {
    found = await fetchJSON(`/api/search?q=${encodeURIComponent(query)}${hidden}`);
  } catch (err) {
    if (seq === searchSeq) searchResultsEl.textContent = `Ricerca non riuscita: ${err.message}`;
    return;
  }
  if (seq !== searchSeq) return; // nel frattempo si e' scritto altro
  searchResultsEl.innerHTML = "";
  if (!found.length) searchResultsEl.appendChild(element("div", "search-empty", "Nessuna cartella trovata."));
  found.forEach((folder) => {
    const { title, date } = splitName(folder.name);
    const row = element("div", "tree-row");
    if (folder.path === state.currentPath) row.classList.add("selected");
    const label = element("span", "folder-label");
    label.title = folder.path;
    label.appendChild(element("span", "folder-name", title));
    const where = [date, folder.parent.split("/").join(" \u203a ")].filter(Boolean).join(" \u00b7 ");
    if (where) label.appendChild(element("span", "folder-date", where));
    row.appendChild(label);
    if (folder.inImmich) row.appendChild(immichBadge());
    if (folder.photoCount > 0) row.appendChild(element("span", "photo-count", folder.photoCount));
    row.addEventListener("click", () => {
      searchResultsEl.querySelectorAll(".selected").forEach((el) => el.classList.remove("selected"));
      row.classList.add("selected");
      openFolder(folder.path);
    });
    searchResultsEl.appendChild(row);
  });
}

searchInput.addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(runSearch, searchInput.value ? 200 : 0);
});
searchInput.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  searchInput.value = "";
  runSearch();
});

// ---- contenuto di una cartella ----

async function openFolder(path) {
  mainEl.scrollTop = 0;
  gridEl.innerHTML = "";
  cardsEl.innerHTML = "";
  thumbObserver.disconnect();
  emptyMsgEl.classList.add("hidden");
  const loading = loadFolder(path);
  revealInTree(path);
  await loading;
}

async function loadFolder(path) {
  state.currentPath = path;
  const seq = ++state.loadSeq;
  const parts = path ? path.split("/") : [];
  renderBreadcrumb(parts);
  titleEl.textContent = parts.length ? splitName(parts[parts.length - 1]).title : "Tutte le cartelle";
  metaEl.textContent = "Carico l'elenco...";  // non i numeri della cartella di prima
  copyNameBtn.classList.toggle("hidden", !path);

  const hidden = state.showHidden ? "&showHidden=1" : "";
  const [photos, folders, siblings] = await Promise.all([
    fetchJSON(`/api/photos?path=${encodeURIComponent(path)}`),
    fetchJSON(`/api/tree?path=${encodeURIComponent(path)}&covers=1${hidden}`),
    path ? fetchJSON(`/api/tree?path=${encodeURIComponent(parts.slice(0, -1).join("/"))}&showHidden=1`) : [],
  ]);
  if (seq !== state.loadSeq) return; // nel frattempo e' stata scelta un'altra cartella

  state.photos = photos;
  renderMeta(parts, photos, folders, siblings.find((f) => f.path === path));
  renderCards(folders);
  renderGrid();
  emptyMsgEl.classList.toggle("hidden", photos.length > 0 || folders.length > 0);
}

function renderBreadcrumb(parts) {
  breadcrumbEl.innerHTML = "";
  if (!parts.length) return;
  const crumbs = [[window.ROOT_LABEL, ""]];
  parts.slice(0, -1).forEach((part, i) => crumbs.push([part, parts.slice(0, i + 1).join("/")]));
  crumbs.forEach(([text, path]) => {
    const link = element("a", "", text);
    link.addEventListener("click", () => openFolder(path));
    breadcrumbEl.append(link, element("span", "", "›"));
  });
}

function renderMeta(parts, photos, folders, info) {
  metaEl.innerHTML = "";
  const date = parts.length ? splitName(parts[parts.length - 1]).date : "";
  if (date) metaEl.appendChild(element("span", "", date));
  if (folders.length) metaEl.appendChild(element("span", "", plural(folders.length, "cartella", "cartelle")));
  if (photos.length) metaEl.appendChild(element("span", "meta-photos", plural(photos.length, "foto", "foto")));
  if (info && info.inImmich) {
    const immich = element("span", "in-immich");
    immich.append(immichBadge(), "Su Immich");
    metaEl.appendChild(immich);
  }
}

function thumbUrl(path) {
  return `/api/thumb?r=2&path=${encodeURIComponent(path)}`;
}

// Il programma risponde sempre subito: 200 = miniatura pronta, 202 = la sta
// preparando (si ripassa fra poco), altro = non si puo' fare.
async function loadThumb(img) {
  if (!img.isConnected) return; // si e' cambiata cartella: non serve piu'
  let status = 0;
  try {
    status = (await fetch(img.dataset.src)).status;
  } catch (err) {
    // programma chiuso o in riavvio: si riprova
  }
  if (!img.isConnected) return;
  if (status === 200) img.src = img.dataset.src;
  else if (status === 202 || status === 0) {
    // Si ripassa solo se il riquadro e' ancora sullo schermo: altrimenti,
    // scorrendo una cartella grande, si accumulavano centinaia di richieste.
    setTimeout(() => img.isConnected && thumbObserver.observe(img), 1500);
  }
  else img.dispatchEvent(new Event("error"));
}

const thumbObserver = new IntersectionObserver((entries) => {
  entries.forEach((entry) => {
    if (!entry.isIntersecting) return;
    thumbObserver.unobserve(entry.target);
    loadThumb(entry.target);
  });
}, { rootMargin: "300px" });

function lazyThumb(img, path) {
  img.dataset.src = thumbUrl(path);
  thumbObserver.observe(img);
}

function renderCards(folders) {
  cardsEl.innerHTML = "";
  folders.forEach((folder) => {
    const { title, date } = splitName(folder.name);
    const card = element("button", "card");
    card.title = folder.name;
    if (folder.hidden) card.classList.add("is-hidden-folder");

    const cover = element("div", "card-cover");
    if (folder.cover) {
      const img = element("img");
      img.alt = "";
      lazyThumb(img, folder.cover);
      img.addEventListener("error", () => { cover.innerHTML = ICON_FOLDER; });
      cover.appendChild(img);
    } else {
      cover.innerHTML = ICON_FOLDER;
    }
    card.appendChild(cover);
    card.appendChild(element("div", "card-title", title));

    const meta = element("div", "card-meta");
    const details = [date, plural(folder.totalCount, "foto", "foto")].filter(Boolean).join(" · ");
    meta.appendChild(element("span", "", details));
    if (folder.inImmich) meta.appendChild(immichBadge());
    card.appendChild(meta);

    card.addEventListener("click", () => openFolder(folder.path));
    cardsEl.appendChild(card);
  });
}

// Le foto si disegnano a gruppi man mano che si scorre: disegnarne decine di
// migliaia tutte insieme bloccava la pagina. Nella griglia ci sono sempre le
// prime N di state.photos.
const GRID_BATCH = 120;
const gridMoreEl = document.getElementById("grid-more");

const gridMoreObserver = new IntersectionObserver((entries) => {
  if (!entries.some((entry) => entry.isIntersecting)) return;
  if (gridEl.children.length >= state.photos.length) return;
  appendThumbs(GRID_BATCH);
  // Se il fondo e' ancora in vista, l'osservatore va risvegliato.
  gridMoreObserver.unobserve(gridMoreEl);
  gridMoreObserver.observe(gridMoreEl);
}, { root: mainEl, rootMargin: "1200px" });

function renderGrid() {
  // Ricaricando la stessa cartella si ridisegnano quante ce n'erano, per non
  // perdere il punto in cui si era arrivati (cambiando cartella e' vuota).
  const count = Math.max(GRID_BATCH, gridEl.children.length);
  gridEl.innerHTML = "";
  appendThumbs(count);
  gridMoreObserver.unobserve(gridMoreEl);
  gridMoreObserver.observe(gridMoreEl);
}

function appendThumbs(count) {
  const from = gridEl.children.length;
  const group = document.createDocumentFragment();
  const added = state.photos.slice(from, from + count);
  added.forEach((photo) => group.appendChild(makeThumb(photo)));
  gridEl.appendChild(group);
}

function makeThumb(photo) {
  const cell = element("button", "thumb");
  cell.title = photo.name;
  cell.dataset.path = photo.path;
  const img = element("img");
  img.decoding = "async";
  img.alt = photo.name;
  lazyThumb(img, photo.path);
  // Senza anteprima si mostra il nome, non l'icona dell'immagine rotta.
  img.addEventListener("error", () => img.replaceWith(element("span", "thumb-name", photo.name)));
  cell.appendChild(img);
  if (photo.isVideo) {
    const playBadge = element("span", "play-badge");
    playBadge.innerHTML = ICON_PLAY;
    cell.appendChild(playBadge);
  }
  const trash = element("span", "thumb-delete");
  trash.title = "Elimina questa foto";
  trash.innerHTML = ICON_TRASH;
  trash.addEventListener("click", (e) => {
    e.stopPropagation(); // non deve aprire la foto
    deletePhoto(photo);
  });
  cell.appendChild(trash);
  // La posizione si cerca al momento: dopo un'eliminazione cambia.
  cell.addEventListener("click", () =>
    openLightbox(state.photos.findIndex((p) => p.path === photo.path)));
  return cell;
}

async function reloadAll() {
  await loadTreeRoot();
  await loadFolder(state.currentPath);
}

// ---- elimina una foto ----

let deleting = false;

async function deletePhoto(photo) {
  if (!photo || deleting) return;
  if (!confirm(`Eliminare "${photo.name}"?\n\nViene tolta dalla cartella e spostata nel _Cestino sul NAS.`)) return;
  deleting = true;
  const open = !lightboxEl.classList.contains("hidden");
  if (open) stopMedia(); // il file non deve essere in lettura mentre si sposta
  try {
    await postJSON("/api/photo/delete", { path: photo.path });
  } catch (err) {
    alert(err.message);
    if (open) showLightboxImage();
    return;
  } finally {
    deleting = false;
  }
  state.photos = state.photos.filter((p) => p.path !== photo.path);
  [...gridEl.children].find((cell) => cell.dataset.path === photo.path)?.remove();
  updatePhotoCount();
  if (!open) return;
  if (!state.photos.length) return closeLightbox();
  state.lightboxIndex = Math.min(state.lightboxIndex, state.photos.length - 1);
  showLightboxImage();
}

function updatePhotoCount() {
  const n = state.photos.length;
  const meta = metaEl.querySelector(".meta-photos");
  if (meta) meta.textContent = plural(n, "foto", "foto");
  const inTree = treeNodes.get(state.currentPath)?.row.querySelector(".photo-count");
  if (inTree) inTree.textContent = n;
}

// ---- lightbox ----

function openLightbox(index) {
  state.lightboxIndex = index;
  showLightboxImage();
  lightboxEl.classList.remove("hidden");
}

// Il browser fa al massimo 6 richieste insieme. Un originale che continua a
// scaricarsi dal NAS dopo che non serve piu' ne occupa una, e dopo poche foto
// anche l'elenco di una cartella restava in coda. Si annulla sempre.
let fullLoader = null;

function stopMedia() {
  if (fullLoader) {
    fullLoader.onload = null;
    fullLoader.src = "";
    fullLoader = null;
  }
  lbImg.removeAttribute("src");
  lbVideo.pause();
  if (lbVideo.hasAttribute("src")) {
    lbVideo.removeAttribute("src");
    lbVideo.load();
  }
}

function closeLightbox() {
  lightboxEl.classList.add("hidden");
  stopMedia();
}

function moveLightbox(delta) {
  if (!state.photos.length) return;
  state.lightboxIndex = (state.lightboxIndex + delta + state.photos.length) % state.photos.length;
  showLightboxImage();
}

function fullUrl(path) {
  return `/api/full?path=${encodeURIComponent(path)}`;
}

function showLightboxImage() {
  const photo = state.photos[state.lightboxIndex];
  if (!photo) return;
  const url = fullUrl(photo.path);
  stopMedia();
  if (photo.isVideo) {
    lbImg.classList.add("hidden");
    lbVideo.classList.remove("hidden");
    lbVideo.src = url;
    lbVideo.play().catch(() => {
      // L'autoplay puo' essere bloccato dal browser: non e' un errore,
      // l'utente preme play a mano dai controlli del video.
    });
  } else {
    lbVideo.classList.add("hidden");
    lbImg.classList.remove("hidden");
    // La miniatura c'e' gia': si vede subito, mentre l'originale arriva
    // dal NAS.
    let fullShown = false;
    const current = () =>
      state.photos[state.lightboxIndex]?.path === photo.path && !lightboxEl.classList.contains("hidden");
    fetch(thumbUrl(photo.path)).then((resp) => {
      if (resp.status === 200 && !fullShown && current()) lbImg.src = thumbUrl(photo.path);
    });
    const full = (fullLoader = new Image());
    full.onload = () => {
      if (!current()) return;
      fullShown = true;
      lbImg.src = url;
    };
    full.src = url;
  }
  lbCaption.textContent = `${photo.name} (${state.lightboxIndex + 1}/${state.photos.length})`;
}

// ---- rinomina / sposta cartelle ----

async function afterFolderChanged(oldPath, newPath) {
  const moved = (p) => (p === oldPath || p.startsWith(oldPath + "/") ? newPath + p.slice(oldPath.length) : p);
  [...expandedPaths].forEach((p) => expandedPaths.add(moved(p)));
  state.currentPath = moved(state.currentPath);
  await reloadAll();
}

async function toggleHideFolder(folder) {
  try {
    await postJSON(folder.hidden ? "/api/folder/unhide" : "/api/folder/hide", {
      path: folder.path,
    });
    const wasCurrentOrParent =
      state.currentPath === folder.path || state.currentPath.startsWith(folder.path + "/");
    // Se la cartella che stavi guardando e' appena stata nascosta, torna
    // all'inizio.
    if (!folder.hidden && wasCurrentOrParent) state.currentPath = "";
    await reloadAll();
  } catch (err) {
    alert(err.message);
  }
}

const deleteModalEl = document.getElementById("delete-modal");
const deleteModalTitleEl = document.getElementById("delete-modal-title");
const deleteConfirmInput = document.getElementById("delete-confirm-input");
const deleteErrorEl = document.getElementById("delete-error");
const deleteConfirmBtn = document.getElementById("delete-confirm");
const deleteCancelBtn = document.getElementById("delete-cancel");

let deleteTarget = null;

function openDeleteModal(folder) {
  deleteTarget = folder;
  deleteModalTitleEl.textContent = folder.name;
  deleteConfirmInput.value = "";
  deleteConfirmBtn.disabled = true;
  deleteErrorEl.classList.add("hidden");
  deleteModalEl.classList.remove("hidden");
  deleteConfirmInput.focus();
}

function closeDeleteModal() {
  deleteModalEl.classList.add("hidden");
  deleteTarget = null;
}

deleteConfirmInput.addEventListener("input", () => {
  deleteConfirmBtn.disabled = !deleteTarget || deleteConfirmInput.value !== deleteTarget.name;
});

deleteCancelBtn.addEventListener("click", closeDeleteModal);
deleteModalEl.addEventListener("click", (e) => {
  if (e.target === deleteModalEl) closeDeleteModal();
});

deleteConfirmBtn.addEventListener("click", async () => {
  if (!deleteTarget) return;
  deleteErrorEl.classList.add("hidden");
  try {
    await postJSON("/api/folder/delete", {
      path: deleteTarget.path,
      confirmName: deleteConfirmInput.value,
    });
    const deletedPath = deleteTarget.path;
    closeDeleteModal();
    if (state.currentPath === deletedPath || state.currentPath.startsWith(deletedPath + "/")) {
      state.currentPath = "";
    }
    await reloadAll();
  } catch (err) {
    deleteErrorEl.textContent = err.message;
    deleteErrorEl.classList.remove("hidden");
  }
});

async function renameFolder(folder) {
  const input = window.prompt(`Nuovo nome per "${folder.name}":`, folder.name);
  if (input === null) return;
  const newName = input.trim();
  if (!newName || newName === folder.name) return;
  try {
    const data = await postJSON("/api/folder/rename", { path: folder.path, newName });
    await afterFolderChanged(folder.path, data.path);
  } catch (err) {
    alert(err.message);
  }
}

const moveModalEl = document.getElementById("move-modal");
const moveModalTitleEl = document.getElementById("move-modal-title");
const moveTreeRootEl = document.getElementById("move-tree-root");
const moveTreeEl = document.getElementById("move-tree");
const moveErrorEl = document.getElementById("move-error");
const moveConfirmBtn = document.getElementById("move-confirm");
const moveCancelBtn = document.getElementById("move-cancel");

const moveState = { sourcePath: "", destPath: "" };

async function openMoveModal(folder) {
  moveState.sourcePath = folder.path;
  moveState.destPath = "";
  moveModalTitleEl.textContent = folder.name;
  moveErrorEl.classList.add("hidden");
  moveTreeEl.innerHTML = "";
  moveTreeRootEl.classList.add("selected");
  moveModalEl.classList.remove("hidden");

  const roots = await fetchJSON("/api/tree?path=");
  const options = {
    rootEl: moveTreeEl,
    onSelect: (f) => {
      moveTreeRootEl.classList.remove("selected");
      moveState.destPath = f.path;
    },
  };
  roots.forEach((f) => makeFolderNode(f, moveTreeEl, options));
}

function closeMoveModal() {
  moveModalEl.classList.add("hidden");
}

moveTreeRootEl.addEventListener("click", () => {
  moveTreeEl.querySelectorAll(".tree-row.selected").forEach((el) => el.classList.remove("selected"));
  moveTreeRootEl.classList.add("selected");
  moveState.destPath = "";
});

moveCancelBtn.addEventListener("click", closeMoveModal);
moveModalEl.addEventListener("click", (e) => {
  if (e.target === moveModalEl) closeMoveModal();
});

moveConfirmBtn.addEventListener("click", async () => {
  moveErrorEl.classList.add("hidden");
  try {
    const data = await postJSON("/api/folder/move", {
      path: moveState.sourcePath,
      destPath: moveState.destPath,
    });
    closeMoveModal();
    await afterFolderChanged(moveState.sourcePath, data.path);
  } catch (err) {
    moveErrorEl.textContent = err.message;
    moveErrorEl.classList.remove("hidden");
  }
});

// ---- nuova cartella ----

document.getElementById("new-folder-btn").addEventListener("click", async () => {
  const where = state.currentPath || window.ROOT_LABEL;
  const name = window.prompt(`Nome della nuova cartella dentro "${where}":`);
  if (!name || !name.trim()) return;
  try {
    const data = await postJSON("/api/folder/create", { path: state.currentPath, name });
    await loadTreeRoot();
    await openFolder(data.path);
  } catch (err) {
    alert(err.message);
  }
});

// ---- aggiungi foto da uno zip ----

const importModalEl = document.getElementById("import-modal");
const zipListEl = document.getElementById("zip-list");
const importNameEl = document.getElementById("import-name");
const importDestEl = document.getElementById("import-dest");
const importRootEl = document.getElementById("import-root");
const importTreeEl = document.getElementById("import-tree");
const importProgressEl = document.getElementById("import-progress");
const importErrorEl = document.getElementById("import-error");
const importConfirmBtn = document.getElementById("import-confirm");
const importCancelBtn = document.getElementById("import-cancel");

const importState = { file: "", destPath: "", busy: false };

function setImportDest(path) {
  importState.destPath = path;
  importDestEl.textContent = path ? path.split("/").join(" / ") : window.ROOT_LABEL;
  importRootEl.classList.toggle("selected", !path);
}

function updateImportButton() {
  importConfirmBtn.disabled = importState.busy || !importState.file || !importNameEl.value.trim();
}

function showImportError(message) {
  importErrorEl.textContent = message;
  importErrorEl.classList.remove("hidden");
}

function selectZip(zip, item) {
  if (importState.busy) return;
  importState.file = zip.file;
  importErrorEl.classList.add("hidden");
  importNameEl.value = zip.suggestedName;
  zipListEl.querySelectorAll(".selected").forEach((el) => el.classList.remove("selected"));
  item.classList.add("selected");
  updateImportButton();
}

async function openImportModal() {
  // Se sta ancora copiando si riapre com'era.
  if (importState.busy) {
    importModalEl.classList.remove("hidden");
    return;
  }
  importState.file = "";
  importNameEl.value = "";
  importErrorEl.classList.add("hidden");
  importProgressEl.classList.add("hidden");
  zipListEl.innerHTML = "";
  importTreeEl.innerHTML = "";
  setImportDest(state.currentPath);
  updateImportButton();
  importModalEl.classList.remove("hidden");

  zipListEl.appendChild(element("div", "zip-empty", "Cerco gli zip in Download..."));
  fillZipList();
  fillImportTree();
}

async function fillZipList() {
  let zips;
  try {
    zips = await fetchJSON("/api/import/zips");
  } catch (err) {
    zipListEl.innerHTML = "";
    showImportError(`Non riesco a leggere la cartella Download: ${err.message}`);
    return;
  }
  zipListEl.innerHTML = "";
  if (!zips.length) {
    zipListEl.appendChild(element("div", "zip-empty",
      "Non ci sono file .zip in Download. Scarica prima l'album da Immich o da Google Foto."));
  }
  zips.forEach((zip) => {
    const item = element("button", "zip-item");
    const when = new Date(zip.modified * 1000).toLocaleString("it-IT", { dateStyle: "short", timeStyle: "short" });
    const size = (zip.size / 1048576).toLocaleString("it-IT", { maximumFractionDigits: 1 });
    item.appendChild(element("span", "", zip.file));
    item.appendChild(element("small", "", `${when} · ${size} MB`));
    item.addEventListener("click", () => selectZip(zip, item));
    zipListEl.appendChild(item);
  });
}

async function fillImportTree() {
  let roots;
  try {
    roots = await fetchTree("");
  } catch (err) {
    showImportError(`Non riesco a leggere le cartelle: ${err.message}`);
    return;
  }
  importTreeEl.innerHTML = "";
  const options = {
    rootEl: importTreeEl,
    onSelect: (folder) => {
      if (!importState.busy) setImportDest(folder.path);
    },
  };
  roots.forEach((folder) => makeFolderNode(folder, importTreeEl, options));
}

async function watchImport() {
  try {
    const status = await fetchJSON("/api/import/status");
    if (status.running) {
      importProgressEl.textContent = `Copio sul NAS: ${status.done} di ${status.total} file`;
      setTimeout(watchImport, 500);
      return;
    }
    importState.busy = false;
    importCancelBtn.textContent = "Annulla";
    importProgressEl.classList.add("hidden");
    if (status.error) {
      showImportError(status.error);
      updateImportButton();
      return;
    }
    importModalEl.classList.add("hidden");
    await loadTreeRoot();
    await openFolder(status.path);
    if (status.warning) alert(status.warning);
  } catch (err) {
    setTimeout(watchImport, 2000);
  }
}

importConfirmBtn.addEventListener("click", async () => {
  importErrorEl.classList.add("hidden");
  importState.busy = true;
  updateImportButton();
  try {
    await postJSON("/api/import/start", {
      file: importState.file,
      destPath: importState.destPath,
      name: importNameEl.value,
    });
  } catch (err) {
    importState.busy = false;
    updateImportButton();
    showImportError(err.message);
    return;
  }
  importCancelBtn.textContent = "Chiudi";
  importProgressEl.textContent = "Copio sul NAS...";
  importProgressEl.classList.remove("hidden");
  watchImport();
});

importNameEl.addEventListener("input", updateImportButton);
importRootEl.addEventListener("click", () => {
  if (importState.busy) return;
  importTreeEl.querySelectorAll(".tree-row.selected").forEach((el) => el.classList.remove("selected"));
  setImportDest("");
});
importCancelBtn.addEventListener("click", () => importModalEl.classList.add("hidden"));
document.getElementById("add-photos-btn").addEventListener("click", openImportModal);

document.getElementById("collapse-btn").addEventListener("click", () => {
  expandedPaths.clear();
  treeEl.querySelectorAll(".tree-children").forEach((el) => el.classList.add("hidden"));
  treeEl.querySelectorAll(".toggle.expanded").forEach((el) => el.classList.remove("expanded"));
  treeEl.scrollTop = 0;
});
document.getElementById("theme-btn").addEventListener("click", () => {
  const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = theme;
  localStorage.setItem("theme", theme);
});
document.getElementById("root-link").addEventListener("click", () => openFolder(""));

reloadAll();
loadImmichStatus();
pollPrecacheStatus();
pollIndexStatus();
// Il controllo di Immich parte insieme all'app: dopo qualche secondo si
// ricaricano stato e badge.
setTimeout(() => {
  loadImmichStatus();
  reloadAll();
}, 4000);
