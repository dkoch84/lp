const $ = (sel) => document.querySelector(sel);

const content = $('#content');   // <main>: the one thing that scrolls

const artistGrid = $('#artist-grid');
const recentSection = $('#recent-section');
const recentGrid = $('#recent-grid');
const albumGrid = $('#album-grid');
const backBtn = $('#back-btn');
const headerTitle = $('#header-title');
const nowPlaying = $('#now-playing');
const npTrack = $('#np-track');
const npArtistAlbum = $('#np-artist-album');
const npStop = $('#np-stop');
const npQueue = $('#np-queue');
const playSheet = $('#play-sheet');
const playSheetTitle = $('#play-sheet-title');
const queueSheet = $('#queue-sheet');
const queueSheetList = $('#queue-sheet-list');
const vinylBtn = $('#vinyl-btn');
const shareBtn = $('#share-btn');
const artistControls = $('#artist-controls');
const searchInput = $('#search');
const sortSelect = $('#sort');
const perRowSelect = $('#per-row');
const albumControls = $('#album-controls');
const albumSortBtn = $('#album-sort');
const albumGridSelectBtn = $('#album-grid-select');
const trackSheet = $('#track-sheet');
const trackSheetBackdrop = $('#track-sheet-backdrop');
const trackSheetTitle = $('#track-sheet-title');
const trackSheetList = $('#track-sheet-list');
const brand = $('#brand');
const brandRelease = $('#brand-release');

let currentArtist = null;
let statusInterval = null;
let allArtists = [];
let recentAlbums = [];
let favoriteAlbums = [];     // /api/favorites: the Favorites view
let currentAlbums = [];
let currentSort = localStorage.getItem('lp.artistSort') || 'alpha';
sortSelect.value = currentSort;
let albumSortDir = localStorage.getItem('lp.albumSort') || 'asc';
let gridMode = false;        // collage cover-selection mode
let gridSelection = [];      // ordered album folders chosen for the collage
let lastStatus = null;       // most recent /api/status, for the track sheet
let artistsLoaded = false;   // the artist grid has been fetched at least once

async function api(path, opts) {
  const res = await fetch(path, opts);
  if (!res.ok) throw new Error(`${res.status}`);
  return res.json();
}

function coverUrl(artist, folder, size) {
  const q = size ? `?size=${encodeURIComponent(size)}` : '';
  return `/api/albums/${encodeURIComponent(artist)}/${encodeURIComponent(folder)}/cover${q}`;
}

// --- Vinyl style ---

vinylBtn.addEventListener('click', () => {
  window.location.href = '/vinyl.html';
});

// --- Share screenshot ---

const shareModal = $('#share-modal');
const shareModalImg = $('#share-modal-img');
const shareModalDownload = $('#share-modal-download');
const shareModalClose = $('#share-modal-close');
const shareModalBackdrop = $('#share-modal-backdrop');
let shareModalUrl = null;

function hideShareModal() {
  shareModal.classList.add('hidden');
  if (shareModalUrl) {
    URL.revokeObjectURL(shareModalUrl);
    shareModalUrl = null;
  }
  shareModalImg.removeAttribute('src');
}

// Dismissing goes back, the same as the track picker, so its history entry is
// consumed and the next back press does not reopen it.
function closeShareModal() {
  if (currentState().share) history.back();
  else hideShareModal();
}

shareBtn.addEventListener('click', async () => {
  shareBtn.disabled = true;
  try {
    const res = await fetch('/api/share', { method: 'POST' });
    if (!res.ok) throw new Error(`${res.status}`);
    const blob = await res.blob();
    const disp = res.headers.get('Content-Disposition') || '';
    const m = disp.match(/filename="([^"]+)"/);
    const name = m ? m[1] : 'lp-share.png';
    if (shareModalUrl) URL.revokeObjectURL(shareModalUrl);
    shareModalUrl = URL.createObjectURL(blob);
    shareModalImg.src = shareModalUrl;
    shareModalDownload.href = shareModalUrl;
    shareModalDownload.download = name;
    navigate({...currentState(), share: true});
  } catch (e) {
    alert('Share failed: ' + e.message);
  } finally {
    shareBtn.disabled = false;
  }
});

shareModalClose.addEventListener('click', closeShareModal);
shareModalBackdrop.addEventListener('click', closeShareModal);
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && !shareModal.classList.contains('hidden')) {
    closeShareModal();
  }
});

// --- Tiles per row ---
//
// One setting for every tile grid (artists, an artist's albums, Favorites,
// Recently played), remembered per device. It keeps two values: one for
// narrow screens (a phone held upright) and one for wide ones (sideways, a
// tablet, a desktop). The picker shows and sets the value for the screen you
// are on, and turning the phone switches between them. Auto is the original
// layout: as many 320px tiles as fit.

const NARROW = window.matchMedia('(max-width: 699px)');

function perRowKey() {
  return NARROW.matches ? 'lp.perRow.narrow' : 'lp.perRow.wide';
}

function applyPerRow() {
  const v = localStorage.getItem(perRowKey()) || 'auto';
  perRowSelect.value = v;
  perRowSelect.title = `Tiles per row on ${NARROW.matches ? 'narrow' : 'wide'} screens`;
  document.documentElement.style.setProperty('--per-row', v === 'auto' ? '' : v);
  document.body.classList.toggle('per-row-fixed', v !== 'auto');
}

perRowSelect.addEventListener('change', () => {
  localStorage.setItem(perRowKey(), perRowSelect.value);
  applyPerRow();
});
NARROW.addEventListener('change', applyPerRow);
applyPerRow();

// --- Search ---

searchInput.addEventListener('input', renderArtists);

sortSelect.addEventListener('change', async () => {
  currentSort = sortSelect.value;
  localStorage.setItem('lp.artistSort', currentSort);
  if (currentSort === 'favorites') await loadFavorites();
  renderArtists();
  content.scrollTop = 0;
});

// --- Artist grid ---

function sortArtists(artists) {
  const byName = (a, b) => a.name.toLowerCase().localeCompare(b.name.toLowerCase());
  const arr = artists.slice();
  if (currentSort === 'recent') {
    arr.sort((a, b) => {
      const la = a.last_played || 0;
      const lb = b.last_played || 0;
      if (lb !== la) return lb - la;
      return byName(a, b);
    });
  } else {
    arr.sort(byName);
  }
  return arr;
}

// --- Recently played ---

function renderRecent() {
  // Only meaningful on the top-level artist view with no active search —
  // a filtered/album view shouldn't carry the recent shelf.
  const searching = searchInput.value.trim() !== '';
  if (currentArtist !== null || searching || recentAlbums.length === 0 ||
      currentSort === 'favorites') {
    recentSection.classList.add('hidden');
    recentGrid.innerHTML = '';
    return;
  }

  recentGrid.innerHTML = '';
  for (const a of recentAlbums) {
    const tile = document.createElement('div');
    tile.className = 'album-tile';
    tile.innerHTML = `
      ${a.has_cover
        ? `<img class="album-cover" src="${coverUrl(a.artist, a.folder, 'thumb')}" alt="" loading="lazy">`
        : `<div class="album-cover-placeholder">&#9835;</div>`
      }
      <div class="album-caption">
        <div class="album-title">${esc(a.name)}</div>
        <div class="album-year">${esc(a.artist)}</div>
      </div>
      <button class="recent-remove" aria-label="Remove from recently played" title="Remove from recently played">&times;</button>
    `;
    tile.addEventListener('click', () => playAlbum(a.artist, a.folder));
    attachCaptionPicker(tile, () => goToTracks(a.artist, a.folder));
    tile.querySelector('.recent-remove').addEventListener('click', (e) => {
      e.stopPropagation();
      removeRecent(a.artist, a.folder);
    });
    recentGrid.appendChild(tile);
  }
  recentSection.classList.remove('hidden');
}

async function removeRecent(artist, folder) {
  try {
    await api(`/api/recent/${encodeURIComponent(artist)}/${encodeURIComponent(folder)}`,
              {method: 'DELETE'});
  } catch {
    // already gone, or the server is away: the reload below shows the truth
  }
  await loadRecent();
}

async function loadRecent() {
  try {
    recentAlbums = await api('/api/recent');
  } catch {
    recentAlbums = [];
  }
  renderRecent();
}

function renderArtists() {
  if (currentSort === 'favorites') return renderFavorites();
  searchInput.placeholder = 'Search artists...';
  const q = searchInput.value.toLowerCase();
  const filtered = allArtists.filter(a => a.name.toLowerCase().includes(q));
  const sorted = sortArtists(filtered);
  renderRecent();

  artistGrid.innerHTML = '';
  for (const a of sorted) {
    const tile = document.createElement('div');
    tile.className = 'artist-tile';
    tile.dataset.name = a.name.toLowerCase();

    let collageHtml;
    if (a.covers.length === 0) {
      collageHtml = `<div class="artist-collage-empty">&#9835;</div>`;
    } else {
      const n = a.covers.length;
      const count = n >= 4 ? 4 : n >= 3 ? 3 : n >= 2 ? 2 : 1;
      const cls = count >= 4 ? 'cols-4' : count === 3 ? 'cols-3' : count >= 2 ? 'cols-2' : 'cols-1';
      const imgs = a.covers.slice(0, count)
        .map(folder => `<img src="${coverUrl(a.name, folder, 'thumb')}" alt="" loading="lazy">`)
        .join('');
      collageHtml = `<div class="artist-collage ${cls}">${imgs}</div>`;
    }

    tile.innerHTML = `
      ${collageHtml}
      <div class="artist-name">${esc(a.name)}</div>
      <div class="artist-count">${a.album_count} album${a.album_count !== 1 ? 's' : ''}</div>
    `;
    tile.addEventListener('click', () => goToArtist(a.name));
    artistGrid.appendChild(tile);
  }
}

// --- Dragging to reorder (the Favorites grid and the Up next list) ---
//
// The dragged item follows the finger; the others slide out of its way (a
// FLIP animation: measure, move in the DOM, animate from the old spot); on
// release it settles into its slot. Listeners live on the window, not the
// grip, because moving an element through the DOM drops pointer capture.

const SLIDE_MS = 160;

function slideReorder(container, dragged, mutate) {
  const others = [...container.children].filter(el => el !== dragged);
  const was = new Map(others.map(el => [el, el.getBoundingClientRect()]));
  mutate();
  for (const el of others) {
    el.style.transition = 'none';
    el.style.transform = '';
  }
  for (const el of others) {
    const a = was.get(el), b = el.getBoundingClientRect();
    const dx = a.left - b.left, dy = a.top - b.top;
    if (!dx && !dy) continue;
    el.style.transform = `translate(${dx}px, ${dy}px)`;
    el.getBoundingClientRect();                       // commit the start point
    el.style.transition = `transform ${SLIDE_MS}ms ease`;
    el.style.transform = '';
  }
}

// Where an element sits in the layout, ignoring any slide in progress: hit
// tests use this so a tile still gliding aside cannot flip back under the finger.
function layoutBox(el) {
  const p = el.offsetParent || document.body;
  const pr = p.getBoundingClientRect();
  // offsetTop/Left ignore the scroll of the boxes between el and its offset
  // parent (here <main>, which scrolls under a non-positioned body): undo it.
  let sx = 0, sy = 0;
  for (let a = el.parentElement; a && a !== p; a = a.parentElement) {
    sx += a.scrollLeft;
    sy += a.scrollTop;
  }
  const left = pr.left + p.clientLeft + el.offsetLeft - p.scrollLeft - sx;
  const top = pr.top + p.clientTop + el.offsetTop - p.scrollTop - sy;
  return {left, top, width: el.offsetWidth, height: el.offsetHeight,
          right: left + el.offsetWidth, bottom: top + el.offsetHeight};
}

function startDrag({item, event, scroller, place, drop, cancel}) {
  const id = event.pointerId;
  const r0 = item.getBoundingClientRect();
  const grab = {x: event.clientX - r0.left, y: event.clientY - r0.top};
  const startNext = item.nextElementSibling;
  let last = {x: event.clientX, y: event.clientY};
  let raf = 0;
  item.classList.add('dragging');
  item.style.transition = 'none';

  // Keep the item under the finger wherever its slot is now.
  const follow = () => {
    item.style.transform = '';
    const slot = item.getBoundingClientRect();
    item.style.transform =
      `translate(${last.x - grab.x - slot.left}px, ${last.y - grab.y - slot.top}px)`;
  };
  const reposition = () => { place(last.x, last.y); follow(); };

  // Hold near an edge of the scrolling area and it scrolls.
  const edgeScroll = () => {
    if (scroller) {
      const box = scroller.getBoundingClientRect();
      const zone = 70;
      let dy = 0;
      if (last.y < box.top + zone) dy = -Math.ceil((box.top + zone - last.y) / 4);
      else if (last.y > box.bottom - zone) dy = Math.ceil((last.y - (box.bottom - zone)) / 4);
      if (dy) {
        scroller.scrollTop += dy;
        reposition();
      }
    }
    raf = requestAnimationFrame(edgeScroll);
  };
  raf = requestAnimationFrame(edgeScroll);

  const onMove = (ev) => {
    if (ev.pointerId !== id) return;
    last = {x: ev.clientX, y: ev.clientY};
    reposition();
  };
  const finish = (ev) => {
    if (ev.pointerId !== id) return;
    cancelAnimationFrame(raf);
    window.removeEventListener('pointermove', onMove);
    window.removeEventListener('pointerup', finish);
    window.removeEventListener('pointercancel', finish);
    item.classList.remove('dragging');
    item.style.transition = `transform ${SLIDE_MS}ms ease`;
    item.style.transform = '';                        // settle into the slot
    setTimeout(() => { item.style.transition = ''; }, SLIDE_MS);
    if (ev.type === 'pointercancel') cancel();
    else drop(item.nextElementSibling !== startNext);
  };
  window.addEventListener('pointermove', onMove);
  window.addEventListener('pointerup', finish);
  window.addEventListener('pointercancel', finish);
}

// --- Favorite albums: rearranging by hand ---
//
// Each favorite tile has a grip (top left). Dragging it moves the tile to the
// slot nearest the finger, in reading order; letting go saves one move, keyed
// by album ("put this before that one"), so a hidden favorite never shifts
// positions. Arrow keys on the grip move it one place.

async function saveFavoriteMove(tile) {
  const next = tile.nextElementSibling;
  const body = {artist: tile.dataset.artist, folder: tile.dataset.folder};
  if (next && next.dataset.artist !== undefined) {
    body.before_artist = next.dataset.artist;
    body.before_folder = next.dataset.folder;
  }
  try {
    await api('/api/favorites/move', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body),
    });
  } catch {
    // unstarred elsewhere meanwhile: show what is really there
    await loadFavorites();
    renderFavorites();
    return;
  }
  // The grid already shows the new order; just bring the list in step, so
  // nothing is redrawn and no cover flickers.
  const order = [...artistGrid.querySelectorAll('.album-tile')]
    .map(t => t.dataset.artist + '\u0000' + t.dataset.folder);
  favoriteAlbums.sort((a, b) => order.indexOf(a.artist + '\u0000' + a.folder) -
                                order.indexOf(b.artist + '\u0000' + b.folder));
}

function placeTileNear(tile, x, y) {
  const others = [...artistGrid.querySelectorAll('.album-tile')].filter(t => t !== tile);
  let best = null, bestDist = Infinity;
  for (const t of others) {
    const b = layoutBox(t);
    const d = Math.hypot(x - (b.left + b.width / 2), y - (b.top + b.height / 2));
    if (d < bestDist) { best = t; bestDist = d; }
  }
  if (!best) return;
  const b = layoutBox(best);
  const sameRow = y >= b.top && y <= b.bottom;
  const before = sameRow ? x < b.left + b.width / 2 : y < b.top + b.height / 2;
  const target = before ? best : best.nextElementSibling;
  if (target !== tile && tile.nextElementSibling !== target) {
    slideReorder(artistGrid, tile, () => artistGrid.insertBefore(tile, target));
  }
}

function attachFavoriteDrag(tile, grip) {
  grip.addEventListener('click', (e) => e.stopPropagation());   // not a play tap
  grip.addEventListener('keydown', async (e) => {
    const tiles = [...artistGrid.querySelectorAll('.album-tile')];
    const i = tiles.indexOf(tile);
    let target;
    if (e.key === 'ArrowUp' || e.key === 'ArrowLeft') target = tiles[i - 1];
    else if (e.key === 'ArrowDown' || e.key === 'ArrowRight') target = tiles[i + 2] || null;
    else return;
    e.preventDefault();
    if (target === undefined || (target === null && i === tiles.length - 1)) return;
    slideReorder(artistGrid, tile, () => artistGrid.insertBefore(tile, target));
    grip.focus();
    await saveFavoriteMove(tile);
  });

  grip.addEventListener('pointerdown', (e) => {
    e.preventDefault();
    e.stopPropagation();
    startDrag({
      item: tile, event: e, scroller: content,
      place: (x, y) => placeTileNear(tile, x, y),
      drop: (moved) => { if (moved) saveFavoriteMove(tile); },
      cancel: async () => { await loadFavorites(); renderFavorites(); },
    });
  });
}

// --- Favorite albums ---
//
// Albums, not artists, carry the star. The sort menu's Favorites shows them in
// place of the artist grid: tap a cover to play, the caption for the tracks,
// the star to unfavorite. The search box filters them by album or artist.

function favButton(album, onChange) {
  const btn = document.createElement('button');
  btn.className = album.favorite ? 'fav-btn is-fav' : 'fav-btn';
  btn.setAttribute('aria-label', album.favorite ? 'Unfavorite album' : 'Favorite album');
  btn.setAttribute('aria-pressed', String(!!album.favorite));
  btn.textContent = album.favorite ? '★' : '☆';
  btn.addEventListener('click', async (e) => {
    e.stopPropagation();
    const next = !album.favorite;
    try {
      await api(`/api/albums/${encodeURIComponent(album.artist)}/${encodeURIComponent(album.folder)}/favorite`, {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({favorite: next}),
      });
      album.favorite = next;
      onChange();
    } catch (err) {
      console.error('Favorite toggle failed', err);
    }
  });
  return btn;
}

async function loadFavorites() {
  try {
    favoriteAlbums = await api('/api/favorites');
  } catch {
    favoriteAlbums = [];
  }
}

function renderFavorites() {
  renderRecent();
  searchInput.placeholder = 'Search favorites...';
  const q = searchInput.value.toLowerCase();
  const shown = favoriteAlbums.filter(a =>
    a.name.toLowerCase().includes(q) || a.artist.toLowerCase().includes(q));

  artistGrid.innerHTML = '';
  if (favoriteAlbums.length === 0) {
    artistGrid.innerHTML = '<p class="grid-empty">No favorite albums yet. Star one from an artist\'s albums.</p>';
    return;
  }
  for (const a of shown) {
    const tile = document.createElement('div');
    tile.className = 'album-tile';
    tile.innerHTML = `
      ${a.has_cover
        ? `<img class="album-cover" src="${coverUrl(a.artist, a.folder, 'thumb')}" alt="" loading="lazy">`
        : `<div class="album-cover-placeholder">&#9835;</div>`
      }
      <div class="album-caption">
        <div class="album-title">${esc(a.name)}</div>
        <div class="album-year">${esc(a.artist)}</div>
      </div>
    `;
    tile.appendChild(favButton(a, async () => {
      // Unstarred here: it leaves the view.
      await loadFavorites();
      renderFavorites();
    }));
    tile.dataset.artist = a.artist;
    tile.dataset.folder = a.folder;
    const grip = document.createElement('button');
    grip.className = 'fav-drag';
    grip.setAttribute('aria-label', `Move ${a.name}: drag, or arrow keys`);
    grip.innerHTML = '&#8801;';
    tile.appendChild(grip);
    attachFavoriteDrag(tile, grip);
    tile.addEventListener('click', () => playAlbum(a.artist, a.folder));
    attachCaptionPicker(tile, () => goToTracks(a.artist, a.folder));
    artistGrid.appendChild(tile);
  }
}

async function showArtists(back = {}) {
  currentArtist = null;
  gridMode = false;
  albumGrid.classList.add('hidden');
  albumControls.classList.add('hidden');
  artistGrid.classList.remove('hidden');
  artistControls.classList.remove('hidden');
  searchInput.value = back.search || '';
  backBtn.classList.add('hidden');
  headerTitle.textContent = '';
  headerTitle.classList.add('hidden');
  brand.classList.remove('hidden');

  const [artists] = await Promise.all([api('/api/artists'), loadFavorites()]);
  allArtists = artists;
  artistsLoaded = true;
  renderArtists();
  // Tiles are square (aspect-ratio), so the grid has its full height before
  // any cover loads and the old offset lands on the same artists.
  content.scrollTop = back.scroll || 0;
  loadRecent();
}

// --- Album grid ---

async function showAlbums(artistName) {
  currentArtist = artistName;
  gridMode = false;
  artistGrid.classList.add('hidden');
  artistControls.classList.add('hidden');
  albumGrid.classList.remove('hidden');
  albumControls.classList.remove('hidden');
  recentSection.classList.add('hidden');
  backBtn.classList.remove('hidden');
  headerTitle.textContent = artistName;
  headerTitle.classList.remove('hidden');
  brand.classList.add('hidden');
  content.scrollTop = 0;   // an artist's albums start at the top, not where the grid was

  currentAlbums = await api(`/api/artists/${encodeURIComponent(artistName)}/albums`);
  renderAlbums();
}

function sortAlbumsByYear(albums) {
  const arr = albums.slice();
  arr.sort((a, b) => {
    const ay = a.year || '', by = b.year || '';
    if (!ay && !by) return a.name.toLowerCase().localeCompare(b.name.toLowerCase());
    if (!ay) return 1;   // year-less albums always last
    if (!by) return -1;
    const cmp = ay.localeCompare(by);
    return albumSortDir === 'desc' ? -cmp : cmp;
  });
  return arr;
}

function renderAlbums() {
  albumSortBtn.innerHTML = `Year ${albumSortDir === 'asc' ? '↑' : '↓'}`;
  albumGridSelectBtn.classList.toggle('active', gridMode);
  albumGridSelectBtn.innerHTML = gridMode ? 'Done' : '&#9638;';

  albumGrid.innerHTML = '';
  for (const a of sortAlbumsByYear(currentAlbums)) {
    const tile = document.createElement('div');
    tile.className = 'album-tile';

    tile.innerHTML = `
      ${a.has_cover
        ? `<img class="album-cover" src="${coverUrl(currentArtist, a.folder, 'thumb')}" alt="" loading="lazy">`
        : `<div class="album-cover-placeholder">&#9835;</div>`
      }
      <div class="album-caption">
        <div class="album-title">${esc(a.name)}</div>
        ${a.year ? `<div class="album-year">${esc(a.year)}</div>` : ''}
      </div>
    `;

    if (gridMode) {
      tile.classList.add('selecting');
      if (a.has_cover) {
        tile.classList.add('selectable');
        const idx = gridSelection.indexOf(a.folder);
        if (idx >= 0) {
          tile.classList.add('selected');
          const badge = document.createElement('div');
          badge.className = 'grid-badge';
          badge.textContent = String(idx + 1);
          tile.appendChild(badge);
        }
        tile.addEventListener('click', () => toggleGridSelect(a.folder));
      }
      // Albums with no cover art can't appear in the collage — not selectable.
    } else {
      a.artist = currentArtist;
      tile.appendChild(favButton(a, renderAlbums));
      tile.addEventListener('click', () => playAlbum(currentArtist, a.folder));
      attachCaptionPicker(tile, () => goToTracks(currentArtist, a.folder));
    }
    albumGrid.appendChild(tile);
  }
}

function toggleGridSelect(folder) {
  const i = gridSelection.indexOf(folder);
  if (i >= 0) gridSelection.splice(i, 1);        // deselect → others renumber
  else if (gridSelection.length < 4) gridSelection.push(folder);
  else return;                                   // cap at 4
  renderAlbums();
}

albumSortBtn.addEventListener('click', () => {
  albumSortDir = albumSortDir === 'asc' ? 'desc' : 'asc';
  localStorage.setItem('lp.albumSort', albumSortDir);
  renderAlbums();
});

albumGridSelectBtn.addEventListener('click', async () => {
  if (!gridMode) {
    // Enter selection mode, pre-seeded with the current collage.
    const art = allArtists.find(a => a.name === currentArtist);
    gridSelection = art && art.covers ? art.covers.slice(0, 4) : [];
    gridMode = true;
    renderAlbums();
  } else {
    // Save the chosen covers (tap order) and exit.
    try {
      const res = await api(`/api/artists/${encodeURIComponent(currentArtist)}/grid`, {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({folders: gridSelection}),
      });
      const art = allArtists.find(a => a.name === currentArtist);
      if (art) art.covers = res.covers;
    } catch (e) {
      console.error('Grid save failed', e);
    }
    gridMode = false;
    renderAlbums();
  }
});

// --- Play ---
//
// A record that is on does not get cut off by a stray tap: when something is
// playing, the tap opens a sheet first. "Play now" is the old behaviour,
// "Play next" lines the album up for when this one ends (server-side queue,
// see lp/queue.py), and anything else leaves the record spinning.

async function playAlbum(artistName, folder, start = 0) {
  const info = await api(`/api/albums/${encodeURIComponent(artistName)}/${encodeURIComponent(folder)}/tracks`);
  const playing = lastStatus && lastStatus.playing;
  const sameAlbum = playing && lastStatus.artist === artistName &&
    lastStatus.album === albumNameFor(artistName, folder);
  if (playing && !(sameAlbum && start > 0)) {
    // Picking a track of the album already on is a seek, not a takeover.
    const choice = await confirmPlay(albumNameFor(artistName, folder), start === 0);
    if (choice === 'next' || choice === 'end') {
      await api('/api/queue', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({path: info.path, next: choice === 'next'}),
      });
      pollStatus();
      return;
    }
    if (choice !== 'now') return;
  }
  await api('/api/play', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({path: info.path, start}),
  });
  // Reflect the just-played album in the Recently Played shelf.
  loadRecent();
}

// --- Track sheet ---
// Tapping an album cover plays it from the top, as always. Tapping the caption
// strip underneath opens this instead, to start from a chosen track. No
// affordance, by design: putting the record on is the point, and skipping into
// the middle of one is a build/test escape hatch.
//
// This began as a long press and that was abandoned. On Chrome/Android the
// browser's own long-press wins the race and shows "copy image / save image",
// and it fires pointercancel, so no amount of preventDefault reliably keeps a
// timer-based hold alive. A plain click on a different element cannot be
// intercepted by anything.

function attachCaptionPicker(tile, onPick) {
  const caption = tile.querySelector('.album-caption');
  if (!caption) return;
  caption.addEventListener('click', (e) => {
    // The tile's own click plays the album; this must not also do that.
    e.stopPropagation();
    onPick();
  });
}

function hideTrackSheet() {
  trackSheet.classList.add('hidden');
  trackSheetList.innerHTML = '';
}

// Dismissing is a history move, not a DOM move: the sheet is a history entry,
// so going back is what closes it, and that keeps the back button and the
// backdrop doing the same thing.
function closeTrackSheet() {
  if (routeState().tracks) history.back();
  else hideTrackSheet();
}

function albumNameFor(artistName, folder) {
  const inView = currentAlbums.find(a => a.folder === folder);
  if (inView) return inView.name;
  const inRecent = recentAlbums.find(a => a.artist === artistName && a.folder === folder);
  return inRecent ? inRecent.name : folder;
}

async function renderTrackSheet(artistName, folder, albumName) {
  let info;
  try {
    info = await api(`/api/albums/${encodeURIComponent(artistName)}/${encodeURIComponent(folder)}/tracks`);
  } catch {
    return;
  }
  if (!info.tracks || info.tracks.length === 0) return;

  // Mark the current track when this is the album already spinning, so
  // picking up where it stopped does not mean counting rows.
  const playingHere = lastStatus && lastStatus.playing &&
    lastStatus.artist === artistName && lastStatus.album === albumName;
  const currentIndex = playingHere ? (lastStatus.track_number || 0) - 1 : -1;

  trackSheetTitle.textContent = albumName || folder;
  trackSheetList.innerHTML = '';
  info.tracks.forEach((name, i) => {
    const li = document.createElement('li');
    if (i === currentIndex) li.classList.add('current');
    // Filenames, not tags: when a track misbehaves it is the file you want
    // to see. Only the extension is trimmed.
    const label = name.replace(/\.[^.]+$/, '');
    li.innerHTML = `<span class="track-sheet-no">${i + 1}</span>` +
                   `<span class="track-sheet-name">${esc(label)}</span>`;
    li.addEventListener('click', async () => {
      closeTrackSheet();
      await playAlbum(artistName, folder, i);
    });   // closeTrackSheet() pops the sheet entry, so back does not reopen it
    trackSheetList.appendChild(li);
  });

  trackSheet.classList.remove('hidden');
  if (currentIndex > 0) {
    const li = trackSheetList.children[currentIndex];
    if (li) li.scrollIntoView({block: 'center'});
  }
}

trackSheetBackdrop.addEventListener('click', closeTrackSheet);
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && !trackSheet.classList.contains('hidden')) closeTrackSheet();
});

// --- Play confirmation sheet ---

let playSheetResolve = null;

function confirmPlay(albumName, canQueue) {
  const onNow = lastStatus ? [lastStatus.artist, lastStatus.album].filter(Boolean).join(' \u00b7 ') : '';
  playSheetTitle.innerHTML =
    `<strong>${esc(onNow)}</strong> is on. Play <strong>${esc(albumName)}</strong>?`;
  // "Play next" jumps the line; "Add to queue" goes to the back of it, which
  // only differs from "Play next" when something is already lined up.
  const queued = lastStatus && lastStatus.queue ? lastStatus.queue.count : 0;
  $('#play-sheet-next').classList.toggle('hidden', !canQueue);
  $('#play-sheet-end').classList.toggle('hidden', !canQueue || queued === 0);
  playSheet.classList.remove('hidden');
  return new Promise((resolve) => { playSheetResolve = resolve; });
}

function settlePlaySheet(choice) {
  playSheet.classList.add('hidden');
  const resolve = playSheetResolve;
  playSheetResolve = null;
  if (resolve) resolve(choice);
}

$('#play-sheet-now').addEventListener('click', () => settlePlaySheet('now'));
$('#play-sheet-next').addEventListener('click', () => settlePlaySheet('next'));
$('#play-sheet-end').addEventListener('click', () => settlePlaySheet('end'));
$('#play-sheet-cancel').addEventListener('click', () => settlePlaySheet('cancel'));
$('#play-sheet-backdrop').addEventListener('click', () => settlePlaySheet('cancel'));

// --- Queue sheet ---

function renderQueueSummary(q) {
  if (!q || !q.count) {
    npQueue.classList.add('hidden');
    npQueue.textContent = '';
    return;
  }
  const more = q.count > 1 ? ` (+${q.count - 1} more)` : '';
  npQueue.textContent = `Next: ${q.next.name}${more}`;
  npQueue.classList.remove('hidden');
}

async function renderQueueSheet() {
  let items = [];
  try {
    items = await api('/api/queue');
  } catch {
    items = [];
  }
  queueSheetList.innerHTML = '';
  if (items.length === 0) {
    queueSheetList.innerHTML = '<li id="queue-sheet-empty">Nothing queued.</li>';
  }
  items.forEach((a, i) => {
    const li = document.createElement('li');
    li.innerHTML =
      `<span class="queue-handle" role="button" tabindex="0" ` +
        `aria-label="Move ${esc(a.name)}: drag, or arrow keys">&#8801;</span>` +
      `<span class="track-sheet-no">${i + 1}</span>` +
      `<span class="queue-name">${esc(a.name)} <span class="queue-artist">${esc(a.artist)}</span></span>` +
      `<button class="queue-remove" aria-label="Remove from queue">&times;</button>`;
    li.querySelector('.queue-remove').addEventListener('click', async () => {
      try {
        await api(`/api/queue/${a.index}`, {method: 'DELETE'});
      } catch {
        // gone already; the re-render shows the truth
      }
      await renderQueueSheet();
      pollStatus();
    });
    attachQueueDrag(li, li.querySelector('.queue-handle'), items, i);
    queueSheetList.appendChild(li);
  });
  queueSheet.classList.remove('hidden');
}

// Drag a row by its handle to reorder the queue (see startDrag); letting go
// sends one move. Arrow keys on the handle
// move it one place. The server refuses a move if the queue changed under you
// (an album ended), and either way the sheet re-reads the queue afterwards.
async function moveQueued(items, from, to) {
  if (to === from || to < 0 || to >= items.length) return;
  try {
    await api('/api/queue/move', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({src: items[from].index, dst: items[to].index,
                            path: items[from].path}),
    });
  } catch {
    // 409: the queue moved on. The re-render shows what is there now.
  }
  await renderQueueSheet();
  pollStatus();
}

function attachQueueDrag(li, handle, items, from) {
  handle.addEventListener('keydown', async (e) => {
    const step = e.key === 'ArrowUp' ? -1 : e.key === 'ArrowDown' ? 1 : 0;
    if (!step) return;
    e.preventDefault();
    await moveQueued(items, from, from + step);
    const moved = queueSheetList.querySelectorAll('.queue-handle')[from + step];
    if (moved) moved.focus();
  });

  handle.addEventListener('pointerdown', (e) => {
    e.preventDefault();
    startDrag({
      item: li, event: e, scroller: queueSheetList,
      place: (x, y) => {
        const rows = [...queueSheetList.children].filter(r => r !== li);
        const before = rows.find(r => {
          const box = layoutBox(r);
          return y < box.top + box.height / 2;
        }) || null;
        if (li.nextElementSibling !== before) {
          slideReorder(queueSheetList, li, () => queueSheetList.insertBefore(li, before));
        }
      },
      // Let the row settle before the sheet is re-read and redrawn.
      drop: (moved) => {
        if (!moved) return;
        const to = [...queueSheetList.children].indexOf(li);
        setTimeout(() => moveQueued(items, from, to), SLIDE_MS);
      },
      cancel: () => renderQueueSheet(),
    });
  });
}

function closeQueueSheet() {
  queueSheet.classList.add('hidden');
}

npQueue.addEventListener('click', renderQueueSheet);
$('#queue-sheet-close').addEventListener('click', closeQueueSheet);
$('#queue-sheet-backdrop').addEventListener('click', closeQueueSheet);
$('#queue-sheet-clear').addEventListener('click', async () => {
  await api('/api/queue/clear', {method: 'POST'});
  closeQueueSheet();
  pollStatus();
});

document.addEventListener('keydown', (e) => {
  if (e.key !== 'Escape') return;
  if (!playSheet.classList.contains('hidden')) settlePlaySheet('cancel');
  if (!queueSheet.classList.contains('hidden')) closeQueueSheet();
  if (!releaseSheet.classList.contains('hidden')) closeReleaseSheet();
  if (!audioSheet.classList.contains('hidden')) closeAudioSheet();
});

// --- Stop ---

npStop.addEventListener('click', async () => {
  await api('/api/stop', {method: 'POST'});
  pollStatus();
});

// --- Back ---

backBtn.addEventListener('click', () => {
  // Up and back are the same move here, so let history do it: the header
  // button and the browser button can never disagree.
  history.back();
});

// --- Status polling ---

async function pollStatus() {
  try {
    const s = await api('/api/status');
    lastStatus = s;
    if (s.playing) {
      nowPlaying.classList.remove('hidden');
      npTrack.textContent = s.track_title || `Track ${s.track_number}`;
      npArtistAlbum.textContent = [s.artist, s.album].filter(Boolean).join(' \u00b7 ');
      renderQueueSummary(s.queue);
    } else {
      nowPlaying.classList.add('hidden');
      renderQueueSummary(null);
    }
  } catch {
    // ignore transient errors
  }
}

function esc(s) {
  const d = document.createElement('div');
  d.textContent = s;
  return d.innerHTML;
}

// --- Release pill and sheet ---
//
// The pill in the header names the release that is running; tapping it opens
// the release sheet: what this is, the notes on GitHub, and on a release
// install (lp.update: ~/lp/current -> releases/<tag>) the update controls. A
// git checkout is never managed and gets the sheet without the controls.

const releaseSheet = $('#release-sheet');
const releaseSheetTitle = $('#release-sheet-title');
const releaseSheetDescribe = $('#release-sheet-describe');
const releaseSheetStatus = $('#release-sheet-status');
const releaseSheetNotes = $('#release-sheet-notes');
const updateCheck = $('#update-check');
const updateIdle = $('#update-idle');
const updateNow = $('#update-now');
const updateCancel = $('#update-cancel');
let updateRestarting = false;
let updateInterval = null;
let lastUpdate = null;

async function loadVersion() {
  try {
    const v = await api('/api/version');
    brandRelease.textContent = v.title || v.release || '';
    releaseSheetTitle.textContent = `lp \u00b7 ${v.title || v.release || ''}`;
    releaseSheetDescribe.textContent = v.describe && v.describe !== v.release
      ? v.describe : (v.commit ? `commit ${v.commit}` : '');
  } catch {
    brandRelease.textContent = '';  // leave the lp wordmark, drop the release tag
  }
}

function openReleaseSheet() {
  releaseSheet.classList.remove('hidden');
  loadUpdate();
}

function closeReleaseSheet() {
  releaseSheet.classList.add('hidden');
}

brand.addEventListener('click', openReleaseSheet);
$('#release-sheet-close').addEventListener('click', closeReleaseSheet);
$('#release-sheet-backdrop').addEventListener('click', closeReleaseSheet);

// --- Updates ---

function ago(ts) {
  if (!ts) return 'never';
  const mins = Math.max(0, Math.round((Date.now() / 1000 - ts) / 60));
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins} min ago`;
  const hours = Math.round(mins / 60);
  return hours < 48 ? `${hours} h ago` : `${Math.round(hours / 24)} days ago`;
}

function renderUpdate(u) {
  lastUpdate = u;
  const show = (el, on) => el.classList.toggle('hidden', !on);
  brandRelease.classList.toggle('update', !!(u && u.managed && u.available));
  if (!u || !u.managed) {
    releaseSheetStatus.textContent = 'This install is a git checkout: it updates with git pull.';
    releaseSheetStatus.className = '';
    show(updateCheck, false);
    show(updateIdle, false);
    show(updateNow, false);
    show(updateCancel, false);
    return;
  }
  const busy = u.state === 'checking' || u.state === 'installing';
  updateCheck.disabled = busy;
  show(updateCheck, !u.available && !u.pending);
  show(updateIdle, !!u.available && !busy && !u.pending);
  show(updateNow, !!u.available && !busy && u.pending !== 'now');
  show(updateCancel, !!u.pending && u.state !== 'installing');
  if (u.url) releaseSheetNotes.href = u.url;

  const current = u.current_title || u.current || 'unknown release';
  const latest = u.latest_title || u.latest;
  let text;
  let cls = '';
  if (u.state === 'installing') {
    const p = u.progress || {};
    const pct = p.total ? ` ${Math.floor(p.done * 100 / p.total)}%` : '';
    text = `${p.phase || 'installing'} ${p.asset || ''}${pct}`.trim();
  } else if (u.state === 'error') {
    text = `Update failed: ${u.error}`;
    cls = 'error';
  } else if (u.state === 'checking') {
    text = 'Checking for a new release\u2026';
  } else if (u.pending === 'idle' && u.installed) {
    text = `${latest} is ready and will start after this album.`;
    cls = 'available';
  } else if (u.pending === 'now' && u.installed) {
    text = `Restarting into ${latest}\u2026`;
    cls = 'available';
  } else if (u.available) {
    text = `${latest} is out. You have ${current}.`;
    cls = 'available';
  } else if (u.checked_at) {
    text = `${current} is the latest release. Checked ${ago(u.checked_at)}.`;
  } else {
    text = `${current}. Not checked yet.`;
  }
  releaseSheetStatus.textContent = text;
  releaseSheetStatus.className = cls;
  if (u.pending === 'now' && u.installed) updateRestarting = true;
}

async function loadUpdate() {
  try {
    const u = await api('/api/update');
    renderUpdate(u);
    updateRestarting = false;
    // Keep polling only where there is something to poll: a checkout is
    // never managed and would otherwise ask every few seconds for nothing.
    // The pill's dot needs it in the background; the sheet needs it live.
    if (u.managed && !updateInterval) updateInterval = setInterval(loadUpdate, 5000);
  } catch {
    if (updateRestarting) releaseSheetStatus.textContent = 'Restarting\u2026';
  }
}

async function updateAction(path, body) {
  try {
    renderUpdate(await api(path, {
      method: 'POST',
      headers: body ? {'Content-Type': 'application/json'} : undefined,
      body: body ? JSON.stringify(body) : undefined,
    }));
  } catch (e) {
    releaseSheetStatus.textContent = `Update request failed (${e.message})`;
    releaseSheetStatus.className = 'error';
  }
}

updateCheck.addEventListener('click', () => updateAction('/api/update/check'));
updateIdle.addEventListener('click', () => updateAction('/api/update/install', {when: 'idle'}));
updateNow.addEventListener('click', () => updateAction('/api/update/install', {when: 'now'}));
updateCancel.addEventListener('click', () => updateAction('/api/update/install', {when: 'cancel'}));

// --- Audio output ---
// The speaker button opens a sheet of the outputs the kiosk can play to (HDMI,
// optical, ...). The top half switches between the ones that are on, right
// away and mid-song; the Outputs list below turns them on and off. The kiosk
// remembers both. The button shows whenever there is more than one output
// connected, even with only one on, so a switched-off one can come back.

const audioBtn = $('#audio-btn');
const audioSheet = $('#audio-sheet');
const audioSheetList = $('#audio-sheet-list');
const audioSheetNote = $('#audio-sheet-note');
const audioSheetError = $('#audio-sheet-error');
const audioOutputs = $('#audio-outputs');

function audioError(msg) {
  audioSheetError.textContent = msg || '';
  audioSheetError.classList.toggle('hidden', !msg);
}

function renderAudio(a) {
  const outputs = a ? a.outputs : [];
  audioBtn.classList.toggle('hidden', outputs.length < 2);

  audioSheetList.innerHTML = '';
  for (const o of outputs.filter(o => o.enabled)) {
    const b = document.createElement('button');
    b.textContent = o.label;
    b.dataset.device = o.id;
    b.classList.toggle('active', o.id === a.device);
    b.addEventListener('click', () => chooseAudio(o.id));
    audioSheetList.appendChild(b);
  }
  audioSheetNote.textContent = a && !a.connected
    ? 'The output you picked is not connected; playing through the default.' : '';
  audioSheetNote.classList.toggle('hidden', !(a && !a.connected));

  audioOutputs.innerHTML = '';
  const on = outputs.filter(o => o.enabled).length;
  for (const o of outputs) {
    const li = document.createElement('li');
    const name = document.createElement('span');
    name.className = 'audio-output-name';
    name.textContent = o.label;
    const sw = document.createElement('button');
    sw.className = 'audio-switch';
    sw.setAttribute('role', 'switch');
    sw.setAttribute('aria-checked', o.enabled ? 'true' : 'false');
    sw.setAttribute('aria-label', o.label);
    sw.dataset.device = o.id;
    // The output playing, and the last one on, cannot be switched off.
    const locked = o.enabled && (o.id === a.device || on <= 1);
    sw.disabled = locked;
    if (locked) {
      sw.title = o.id === a.device ? 'Playing: switch to another output first'
                                   : 'At least one output stays on';
    }
    sw.addEventListener('click', () => enableAudio(o.id, !o.enabled));
    li.append(name, sw);
    audioOutputs.appendChild(li);
  }
}

async function loadAudio() {
  try {
    renderAudio(await api('/api/settings/audio'));
  } catch {
    renderAudio(null);
  }
}

async function audioPost(path, body) {
  audioError('');
  const res = await fetch(path, {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    audioError(data.detail || `Could not change the output (${res.status})`);
    return loadAudio();
  }
  renderAudio(data);
}

const chooseAudio = (device) => audioPost('/api/settings/audio', {device});
const enableAudio = (id, enabled) => audioPost('/api/settings/audio/outputs', {id, enabled});

function openAudioSheet() {
  audioError('');
  audioSheet.classList.remove('hidden');
  loadAudio();   // a USB output may have come or gone since the page loaded
}

function closeAudioSheet() {
  audioSheet.classList.add('hidden');
}

// The button's own visibility depends on the list, so it can't be the only
// way to refresh it: ask again whenever the page comes back into view (the
// phone unlocked, the tab reopened), or a list read while an output was
// missing would keep the button hidden until a reload.
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible') loadAudio();
});

audioBtn.addEventListener('click', openAudioSheet);
$('#audio-sheet-close').addEventListener('click', closeAudioSheet);
$('#audio-sheet-backdrop').addEventListener('click', closeAudioSheet);

// --- Routing ---
//
// The UI is a single page, so without this the back button leaves the site
// instead of going up a level, which is what everyone expects a website to do.
// Each view and the track picker is a history entry described entirely by the
// URL, so back, forward, reload, and a pasted link all behave.
//
//   /                        the artist grid
//   /?artist=Pallbearer      that artist's albums
//   /?artist=X&tracks=Y      the track picker open over them
//
// Query string rather than path segments on purpose: the app is served by
// StaticFiles at "/", so /artist/X would 404 on a reload while /?artist=X
// serves index.html and lets the router sort it out.

function routeState() {
  const p = new URLSearchParams(location.search);
  return {artist: p.get('artist') || null, tracks: p.get('tracks') || null,
          share: false};
}

// The state actually in effect. `share` is carried in the history entry but
// deliberately NOT in the URL: the screenshot is the result of an action, and a
// URL saying "share" would take a fresh one on every reload. So it survives
// back and forward within a session and dies on reload, which is right.
function currentState() {
  return history.state || routeState();
}

function routeUrl(state) {
  const p = new URLSearchParams();      // note: `share` is intentionally absent
  if (state.artist) p.set('artist', state.artist);
  if (state.tracks) p.set('tracks', state.tracks);
  const q = p.toString();
  return q ? `${location.pathname}?${q}` : location.pathname;
}

// Renders whatever the given state describes. The ONLY place that decides what
// is on screen, so pushing history and responding to back run the same code.
async function applyRoute(state) {
  if (state.artist) {
    if (currentArtist !== state.artist) {
      try {
        await showAlbums(state.artist);
      } catch {
        // A stale or hand-typed artist. Fall back rather than showing nothing.
        return navigate({artist: null, tracks: null}, {replace: true});
      }
    }
  } else if (currentArtist !== null || !artistsLoaded) {
    await showArtists(state.grid);
  }

  if (state.tracks) {
    await renderTrackSheet(state.artist, state.tracks,
                           albumNameFor(state.artist, state.tracks));
  } else {
    hideTrackSheet();
  }

  // Only re-show if the image is still in hand. Going back revokes the blob, so
  // a forward press afterwards has nothing to show and should stay closed.
  if (state.share && shareModalUrl) shareModal.classList.remove('hidden');
  else hideShareModal();
}

// Leaving the artist grid for a new entry: write where you were into the
// grid's own history entry, so walking back to it puts you there again. Kept
// in history.state, not the URL, like `share`: a reload starts at the top.
function rememberArtistGrid() {
  if (currentArtist !== null || !artistsLoaded) return;
  const grid = {scroll: content.scrollTop, search: searchInput.value};
  history.replaceState({...currentState(), grid}, '', location.href);
}

function navigate(state, {replace = false} = {}) {
  if (!replace) rememberArtistGrid();
  const url = routeUrl(state);
  if (replace) history.replaceState(state, '', url);
  else history.pushState(state, '', url);
  return applyRoute(state);
}

const goToArtist = (name) => navigate({artist: name, tracks: null});
// The picker is reachable from the Recently Played shelf too, where no artist
// is in view. Naming the artist anyway keeps the URL self-contained, so a
// reload lands on that artist's albums with the picker open.
const goToTracks = (artist, folder) => navigate({artist, tracks: folder});

window.addEventListener('popstate', (e) => {
  applyRoute(e.state || routeState());
});

async function startRouter() {
  const state = routeState();
  if (!state.artist && !state.tracks) {
    return navigate(state, {replace: true});
  }
  // A pasted link lands mid-app with nothing behind it, so back (and the header
  // back button, which is the same thing) would leave the site. Seed the levels
  // underneath as history entries WITHOUT rendering them: no wasted fetch and
  // no flash of the artist grid, and popstate renders each one if you walk back
  // into it.
  const base = {artist: null, tracks: null};
  history.replaceState(base, '', routeUrl(base));
  if (state.tracks && state.artist) {
    const view = {artist: state.artist, tracks: null};
    history.pushState(view, '', routeUrl(view));
  }
  return navigate(state);
}

// --- Init ---

startRouter();
loadVersion();
statusInterval = setInterval(pollStatus, 3000);
pollStatus();
loadUpdate();
loadAudio();

// --- PWA service worker ---
// Registered from the mount root so its scope is "/", letting it control
// navigations and the shell. See static/sw.js; it never caches /api/*.
if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
  });
}
