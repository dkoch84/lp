// lp discover web UI: static, talks only to the API under api/.
// Routes live in the hash (#/album/12, #/person/<key>) so any static server
// can host it.

const view = document.getElementById('view');
const search = document.getElementById('search');
const sideStatus = document.getElementById('side-status');

let albumsCache = null;      // the album list, fetched once for search
let route = '';              // the current hash, to drop stale renders
let focusOpen = false;       // the Albums page's Focus panel

// ---------- helpers ----------

async function api(path) {
  const res = await fetch(`api/${path}`);
  if (!res.ok) throw new Error(`${res.status}`);
  return res.json();
}

async function send(method, path, body) {
  const res = await fetch(`api/${path}`, {method, headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body)});
  if (!res.ok) throw new Error(`${res.status}`);
  return res.json();
}

async function allAlbums() {
  if (!albumsCache) albumsCache = await api('albums');
  return albumsCache;
}

// el('div', {class: 'x'}, child, 'text', ...): DOM without innerHTML, so tag
// text never turns into markup.
function el(tag, attrs, ...children) {
  const svg = ['svg', 'path', 'circle', 'rect'].includes(tag);
  const node = svg ? document.createElementNS('http://www.w3.org/2000/svg', tag)
    : document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class') node.setAttribute('class', v);
    else if (k === 'style' && typeof v === 'object') {
      for (const [prop, val] of Object.entries(v)) {
        if (prop.startsWith('--')) node.style.setProperty(prop, val);
        else node.style[prop] = val;
      }
    }
    else if (k.startsWith('on')) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? '' : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false || c === '') continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

const icon = (...paths) => el('svg', {viewBox: '0 0 24 24', 'aria-hidden': 'true'}, paths.map((d) => el('path', {d})));

const ICONS = {
  artists: ['M12 12.3a3.8 3.8 0 1 0 0-7.6 3.8 3.8 0 0 0 0 7.6z', 'M4.5 20.5c1.2-4 4.1-6 7.5-6s6.3 2 7.5 6'],
  albums: ['M12 20.5a8.5 8.5 0 1 0 0-17 8.5 8.5 0 0 0 0 17z', 'M12 14.2a2.2 2.2 0 1 0 0-4.4 2.2 2.2 0 0 0 0 4.4z'],
  tracks: ['M9 18.5V5.5l10-2v13', 'M9 18.5a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0zM19 16.5a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0z'],
  people: ['M8.5 12.2a3.2 3.2 0 1 0 0-6.4 3.2 3.2 0 0 0 0 6.4zM16.5 12.1a2.6 2.6 0 1 0 0-5.2 2.6 2.6 0 0 0 0 5.2z', 'M2.8 19.5c.9-3.3 3.1-5 5.7-5s4.8 1.7 5.7 5M14 14.6c.8-.4 1.6-.6 2.5-.6 2.2 0 4 1.4 4.8 4.3'],
  time: ['M12 20.5a8.5 8.5 0 1 0 0-17 8.5 8.5 0 0 0 0 17z', 'M12 7.5V12l3 2'],
  labels: ['M3.5 12.6V4.5a1 1 0 0 1 1-1h8.1l8 8a1 1 0 0 1 0 1.4l-7.7 7.7a1 1 0 0 1-1.4 0z', 'M8.3 9.7a1.4 1.4 0 1 0 0-2.8 1.4 1.4 0 0 0 0 2.8z'],
};

function duration(seconds) {
  const s = Math.round(seconds || 0);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const ss = String(s % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`;
}

function longDuration(seconds) {
  const h = Math.round(seconds / 3600);
  return h >= 48 ? `${Math.round(h / 24)} days` : `${h} hours`;
}

const num = (n) => Number(n || 0).toLocaleString();
const plural = (n, word) => `${num(n)} ${word}${n === 1 ? '' : 's'}`;
const cap = (s) => (s ? s[0].toUpperCase() + s.slice(1) : s);

const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August',
  'September', 'October', 'November', 'December'];

// '2001-10-27' -> '27 October 2001'; '2001-10' -> 'October 2001'; '2001' as is.
function fmtDate(d) {
  if (!d) return '';
  const [y, m, day] = d.split('-');
  if (!m) return y;
  const month = MONTHS[Number(m) - 1] || '';
  return day ? `${Number(day)} ${month} ${y}` : `${month} ${y}`;
}

function ago(epoch, verb = 'Added') {
  if (!epoch) return '';
  const days = Math.floor((Date.now() / 1000 - epoch) / 86400);
  if (days < 1) return `${verb} today`;
  if (days < 2) return `${verb} yesterday`;
  if (days < 60) return `${verb} ${days} days ago`;
  if (days < 730) return `${verb} ${Math.round(days / 30)} months ago`;
  return `${verb} ${Math.round(days / 365)} years ago`;
}

function hue(text) {
  let h = 0;
  for (const ch of text || '') h = (h * 31 + ch.charCodeAt(0)) % 360;
  return h;
}

function initials(name) {
  const words = (name || '?').replace(/[^\p{L}\p{N} ]/gu, ' ').trim().split(/\s+/);
  return ((words[0] || '?')[0] + (words.length > 1 ? words[words.length - 1][0] : '')).toUpperCase();
}

const photoCredit = (url) => (url.includes('bandcamp.com') ? 'Photo: Bandcamp' : 'Photo: Wikimedia Commons');

// Tiles get small thumbnails; big = the album page's cover and the banners.
const coverUrl = (id, big) => `api/albums/${id}/cover${big ? '?w=1200' : ''}`;
const photoUrl = (key, big) => `api/images/artist/${encodeURIComponent(key)}${big ? '?w=1200' : ''}`;
const personHref = (key) => `#/person/${encodeURIComponent(key)}`;
const albumHref = (id) => `#/album/${id}`;
const albumsHref = (params) => `#/albums?${new URLSearchParams(params)}`;

function img(src) {
  const i = el('img', {src, alt: '', loading: 'lazy', decoding: 'async'});
  i.addEventListener('load', () => i.classList.add('loaded'));
  i.addEventListener('error', () => i.remove());
  return i;
}

function noArt(text) {
  return el('div', {class: 'noart', style: {'--h': hue(text)}}, initials(text));
}

// A round face: the person's photo when there is one, else their initials.
function avatar(name, photoKey, size) {
  const a = el('div', {class: 'avatar', style: {'--h': hue(name)}},
    photoKey ? el('img', {src: photoUrl(photoKey), alt: '', loading: 'lazy'}) : initials(name));
  if (size) Object.assign(a.style, {width: `${size}px`, height: `${size}px`, fontSize: `${size / 2.6}px`});
  return a;
}

function creditText(role, detail) {
  if (role === 'instrument') return detail || 'instrument';
  if (role === 'vocal') return detail || 'vocals';
  return detail ? `${role} (${detail})` : role;
}

// The page's colour from a cover: a weighted average of its most vivid
// pixels, so the hero glows in the album's own colour.
function tintFrom(url, target) {
  const image = new Image();
  image.onload = () => {
    const c = document.createElement('canvas');
    c.width = c.height = 32;
    const g = c.getContext('2d', {willReadFrequently: true});
    g.drawImage(image, 0, 0, 32, 32);
    const px = g.getImageData(0, 0, 32, 32).data;
    let r = 0, gg = 0, b = 0, w = 0;
    for (let i = 0; i < px.length; i += 4) {
      const max = Math.max(px[i], px[i + 1], px[i + 2]);
      const min = Math.min(px[i], px[i + 1], px[i + 2]);
      const weight = ((max - min) / 255) ** 2 * (max / 255) + 0.004;
      r += px[i] * weight; gg += px[i + 1] * weight; b += px[i + 2] * weight; w += weight;
    }
    target.style.setProperty('--tint', `${Math.round(r / w)}, ${Math.round(gg / w)}, ${Math.round(b / w)}`);
  };
  image.src = url;
}

// ---------- building blocks ----------

function albumTile(a, caption, above) {
  return el('a', {class: 'tile', href: albumHref(a.id)},
    el('div', {class: 'art'}, a.has_cover ? img(coverUrl(a.id)) : noArt(a.title),
      a.rating != null ? el('span', {class: 'rated', title: `Rated ${a.rating}/10`}, a.rating) : null),
    above ? el('div', {class: 'when'}, above) : null,
    el('div', {class: 't', title: a.title}, a.title),
    el('div', {class: 'a'}, caption !== undefined ? caption : [a.artist, a.year].filter(Boolean).join(' · ')));
}

function artistTile(a) {
  const years = a.first ? (a.first === a.last ? a.first : `${a.first}-${a.last}`) : '';
  return el('a', {class: 'tile round', href: personHref(a.key)},
    el('div', {class: 'art'}, a.image ? img(photoUrl(a.key)) : a.cover ? img(coverUrl(a.cover)) : noArt(a.name)),
    el('div', {class: 't', title: a.name}, a.name),
    el('div', {class: 'a'}, a.origin || [plural(a.albums, 'album'), years].filter(Boolean).join(' · ')));
}

function genreTile(g) {
  const covers = g.covers.slice(0, 4);
  while (covers.length && covers.length < 4) covers.push(covers[covers.length % covers.length]);
  return el('a', {class: 'tile genre-tile', href: albumsHref({genre: g.genre})},
    el('div', {class: 'art'}, covers.length ? covers.map((id) => img(coverUrl(id))) : noArt(g.genre),
      el('div', {class: 'name'}, g.genre)),
    el('div', {class: 'a'}, plural(g.albums, 'album')));
}

function personCard(p, does, n) {
  return el('a', {class: 'person-card', href: personHref(p.key)},
    avatar(p.person, p.image ? p.key : null),
    el('div', {class: 'who'},
      el('div', {class: 'name'}, p.person),
      does ? el('div', {class: 'does'}, does) : null),
    n !== undefined ? el('span', {class: 'num'}, n) : null);
}

function row(items) {
  const strip = el('div', {class: 'row'}, items);
  const step = () => strip.clientWidth * 0.8;
  const left = el('button', {class: 'arrow l', 'aria-label': 'Back', hidden: true,
    onclick: () => strip.scrollBy({left: -step(), behavior: 'smooth'})}, icon('m15 5-7 7 7 7'));
  const right = el('button', {class: 'arrow r', 'aria-label': 'More',
    onclick: () => strip.scrollBy({left: step(), behavior: 'smooth'})}, icon('m9 5 7 7-7 7'));
  const sync = () => {
    left.hidden = strip.scrollLeft < 8;
    right.hidden = strip.scrollLeft + strip.clientWidth >= strip.scrollWidth - 8;
  };
  strip.addEventListener('scroll', sync, {passive: true});
  requestAnimationFrame(sync);
  return el('div', {class: 'row-wrap'}, strip, left, right);
}

function sectionHead(title, opts = {}) {
  return el('div', {class: 'section-head'},
    el('h2', {}, title),
    opts.count !== undefined ? el('span', {class: 'count'}, opts.count) : null,
    opts.more ? el('a', {class: 'more', href: opts.more}, opts.moreText || 'More') : null);
}

function section(title, content, opts = {}) {
  return el('section', {class: 'section'}, sectionHead(title, opts), content);
}

function heroBackdrop(hero, coverId) {
  if (!coverId) return;
  const url = coverUrl(coverId);
  const bd = el('div', {class: 'backdrop', style: {backgroundImage: `url("${url}")`}});
  hero.prepend(bd);
  const probe = new Image();
  probe.onload = () => bd.classList.add('on');
  probe.src = url;
  tintFrom(url, hero);
}

function shuffle(list) {
  const a = list.slice();
  for (let i = a.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [a[i], a[j]] = [a[j], a[i]];
  }
  return a;
}

// Text from Wikipedia: its paragraphs, folded to a few lines with a way to
// read the rest, and a link back to the article it came from.
function prose(text, sourceUrl, sourceName) {
  const paragraphs = text.split(/\n+/).map((t) => t.trim()).filter(Boolean);
  const body = el('div', {class: 'prose'}, paragraphs.map((t) => el('p', {}, t)));
  const long = text.length > 560;
  if (long) body.classList.add('clamped');
  const more = long ? el('button', {onclick: () => {
    const open = body.classList.toggle('clamped');
    more.textContent = open ? 'Read more' : 'Show less';
  }}, 'Read more') : null;
  return [body, el('div', {class: 'prose-foot'}, more,
    sourceUrl ? el('a', {href: sourceUrl, target: '_blank', rel: 'noopener'}, `${sourceName} ↗`) : null)];
}

function facts(pairs) {
  return el('dl', {class: 'facts'}, pairs.filter(([, v]) => v).map(([k, v]) =>
    el('div', {}, el('dt', {}, k), el('dd', {}, v))));
}

function genreChips(genres) {
  if (!genres || !genres.length) return null;
  return el('div', {class: 'genre-chips'}, genres.map((g) =>
    el('a', {class: 'genre-chip', href: albumsHref({genre: g})}, g)));
}

// ---------- pages ----------

function greeting() {
  const h = new Date().getHours();
  return h < 5 ? 'Good night' : h < 12 ? 'Good morning' : h < 18 ? 'Good afternoon' : 'Good evening';
}

async function pageHome() {
  const [status, stats, recent, played, artists, disc, rec] = await Promise.all([
    api('status'), api('stats?limit=24'), api('albums?sort=added&limit=24'),
    api('albums/listened?limit=24').catch(() => []), api('artists'),
    api('discover?paths=0&threads=0'), api('recommended?limit=24')]);
  const albums = await allAlbums();
  const maxDecade = Math.max(1, ...stats.decades.map((d) => d.albums));
  const pictured = shuffle(artists.filter((a) => a.image));
  const faces = pictured.length >= 8 ? pictured : [...pictured, ...shuffle(artists.filter((a) => !a.image))];
  const stat = (icn, n, label, href) => el(href ? 'a' : 'div', {class: 'stat', href},
    icon(...ICONS[icn]), el('div', {}, el('b', {}, typeof n === 'number' ? num(n) : n), el('span', {}, label)));

  return [
    el('div', {class: 'home-head'},
      el('h1', {}, greeting()),
      el('div', {class: 'stat-tiles'},
        stat('artists', status.artists, 'Artists', '#/artists'),
        stat('albums', status.albums, 'Albums', '#/albums'),
        stat('tracks', status.tracks, 'Tracks'),
        stat('people', status.people, 'Credits', '#/people'),
        stat('time', longDuration(status.duration), 'Playing time'))),
    el('section', {class: 'band'},
      sectionHead('Recently added', {more: albumsHref({sort: 'added'})}),
      row(recent.map((a) => albumTile(a, undefined, ago(a.added))))),
    played.length ? section('Recently played',
      row(played.map((a) => albumTile(a, undefined, ago(a.listened, 'Played'))))) : null,
    section('Artists', row(faces.slice(0, 24).map(artistTile)), {more: '#/artists'}),
    stats.genres.length ? section('Genres', row(stats.genres.map(genreTile)), {more: '#/genres'}) : null,
    rec.artists.length ? section('For you', row(rec.artists.map((a) => outsideCard(a))), {more: '#/discover'}) : null,
    disc.this_week.length ? section('Released this week', row(disc.this_week.map((a) =>
      albumTile(a, `${a.artist} · ${a.year}`, `${plural(a.years, 'year')} ago`)))) : null,
    section('Random', row(shuffle(albums).slice(0, 18).map((a) => albumTile(a))),
      {moreText: 'Shuffle', more: `#/?r=${Date.now()}`}),
    section('Most credited', el('div', {class: 'people'},
      stats.people.slice(0, 12).map((p) => personCard(p, p.roles.slice(0, 3).join(', '), plural(p.albums, 'album')))),
    {more: '#/people'}),
    el('section', {class: 'section'}, el('div', {class: 'panels'},
      el('div', {class: 'panel'}, el('h3', {}, 'Decades'),
        el('div', {class: 'decades'}, stats.decades.map((d) => el('a', {href: albumsHref({decade: d.decade})},
          el('span', {class: 'n'}, d.albums),
          el('span', {class: 'col', style: {height: `${(100 * d.albums) / maxDecade * 0.78}%`}}),
          el('span', {class: 'd'}, `'${d.decade.slice(2)}`))))),
      el('div', {class: 'panel'}, el('h3', {}, 'Labels'),
        el('div', {class: 'tags'}, stats.labels.slice(0, 16).map((l) =>
          el('a', {class: 'tag', href: albumsHref({label: l.label})}, l.label, el('span', {class: 'n'}, l.albums))))),
      el('div', {class: 'panel'}, el('h3', {}, 'Release types'),
        el('div', {class: 'tags'}, stats.release_types.map((t) =>
          el('a', {class: 'tag', href: albumsHref({type: t.type})}, cap(t.type), el('span', {class: 'n'}, t.albums))))))),
  ];
}

const FOCUS = [['genre', 'Genre'], ['decade', 'Decade'], ['media', 'Format'], ['type', 'Type'], ['label', 'Label']];

async function pageAlbums(params) {
  const sort = params.get('sort') || 'artist';
  const filters = new URLSearchParams();
  for (const [key] of FOCUS) if (params.get(key)) filters.set(key, params.get(key));
  const [albums, facetData] = await Promise.all([
    api(`albums?${new URLSearchParams([...filters, ['sort', sort]])}`), api(`albums/facets?${filters}`)]);

  const withParam = (key, value) => {
    const p = new URLSearchParams(params);
    if (value === null) p.delete(key); else p.set(key, value);
    return `#/albums?${p}`;
  };
  const tab = (key, text) => el('a', {class: sort === key ? 'on' : '', href: withParam('sort', key)}, text);

  const panel = el('div', {class: 'focus-panel', hidden: !focusOpen}, FOCUS.map(([key, title]) => {
    const values = facetData[key] || [];
    if (!values.length) return null;
    const list = el('div', {});
    const show = (n) => list.replaceChildren(...values.slice(0, n).map((v) =>
      el('a', {class: filters.get(key) === v.value ? 'on' : '', href: withParam(key, filters.get(key) === v.value ? null : v.value)},
        el('span', {}, key === 'type' ? cap(v.value) : v.value), el('span', {class: 'n'}, v.albums))));
    show(8);
    const more = values.length > 8 ? el('button', {onclick: () => { show(values.length); more.remove(); }}, 'View more') : null;
    return el('div', {class: 'focus-col'}, el('h4', {}, title), list, more);
  }));
  const toggle = el('button', {class: `focus-toggle${focusOpen ? ' open' : ''}`, onclick: () => {
    focusOpen = !focusOpen;
    panel.hidden = !focusOpen;
    toggle.classList.toggle('open', focusOpen);
  }}, icon('m6 9 6 6 6-6'), 'Focus');

  const active = [...filters].map(([key, value]) => el('a', {class: 'focus-chip', href: withParam(key, null)},
    key === 'type' ? cap(value) : value, el('span', {class: 'x'}, icon('M6 6l12 12M18 6 6 18'))));
  const [firstKey, firstValue] = [...filters][0] || [];
  const title = firstValue ? (firstKey === 'decade' ? `The ${firstValue}` : cap(firstValue)) : 'Albums';

  return [
    el('div', {class: 'page-title'},
      el('div', {}, firstKey ? el('div', {class: 'eyebrow'}, Object.fromEntries(FOCUS)[firstKey]) : null,
        el('h1', {}, title)),
      el('span', {class: 'sub'}, plural(albums.length, 'album'))),
    el('div', {class: 'focus-bar'}, toggle, active,
      el('div', {class: 'tabs sort'}, tab('artist', 'Artist'), tab('year', 'Year'), tab('added', 'Added'), tab('title', 'Title'), tab('rating', 'Rating'))),
    panel,
    el('section', {class: 'section', style: {marginTop: '28px'}},
      el('div', {class: 'grid'}, albums.map((a) => albumTile(a)))),
  ];
}

async function pageArtists() {
  const artists = await api('artists');
  return [
    el('div', {class: 'page-title'}, el('h1', {}, 'Artists'), el('span', {class: 'sub'}, num(artists.length))),
    el('section', {class: 'section', style: {marginTop: '30px'}},
      el('div', {class: 'grid'}, artists.map(artistTile))),
  ];
}

async function pageGenres() {
  const stats = await api('stats?limit=300');
  return [
    el('div', {class: 'page-title'}, el('h1', {}, 'Genres'), el('span', {class: 'sub'}, num(stats.genres.length))),
    el('section', {class: 'section', style: {marginTop: '30px'}},
      el('div', {class: 'grid'}, stats.genres.map(genreTile))),
  ];
}

async function pagePeople() {
  const people = await api('people?limit=400');
  return [
    el('div', {class: 'page-title'}, el('h1', {}, 'Credits'),
      el('span', {class: 'sub'}, num(people.length))),
    el('section', {class: 'section', style: {marginTop: '30px'}},
      el('div', {class: 'people'}, people.map((p) =>
        personCard(p, p.roles.slice(0, 4).join(', '), p.albums)))),
  ];
}

async function pageLabels() {
  const labels = await api('labels');
  return [
    el('div', {class: 'page-title'}, el('h1', {}, 'Labels'), el('span', {class: 'sub'}, num(labels.length))),
    el('section', {class: 'section', style: {marginTop: '30px'}},
      el('div', {class: 'grid'}, labels.map((l) =>
        el('a', {class: 'tile', href: albumsHref({label: l.label})},
          el('div', {class: 'art'}, l.cover ? img(coverUrl(l.cover)) : noArt(l.label)),
          el('div', {class: 't'}, l.label),
          el('div', {class: 'a'}, `${plural(l.albums, 'album')}${l.first ? ` · ${l.first === l.last ? l.first : `${l.first}-${l.last}`}` : ''}`))))),
  ];
}

// One line per person in a group: everything they did, each with the tracks
// it covers when that is not the whole album.
function creditPeople(lines) {
  const people = new Map();
  for (const c of lines) {
    if (!people.has(c.key)) people.set(c.key, {key: c.key, person: c.person, image: c.image, did: []});
    people.get(c.key).did.push(c);
  }
  return [...people.values()];
}

function creditLine(p) {
  const what = [];
  p.did.forEach((c, i) => {
    if (i) what.push(', ');
    what.push(creditText(c.role, c.detail));
    if (c.tracks) what.push(el('span', {class: 'on'}, `(${c.tracks})`));
  });
  return el('div', {class: 'credit'},
    avatar(p.person, p.image ? p.key : null),
    el('div', {},
      el('a', {class: 'who', href: personHref(p.key)}, p.person),
      el('div', {class: 'what'}, what)));
}

const WRITING = new Set(['composer', 'lyricist', 'writer']);

function trackItem(t, albumArtist) {
  const li = el('li', {});
  const writers = [...new Set(t.credits.filter((c) => WRITING.has(c.role)).map((c) => c.person))];
  const extra = t.credits.length
    ? el('ul', {class: 'tc', hidden: true}, t.credits.map((c) =>
      el('li', {}, el('a', {href: personHref(c.key)}, c.person), ` · ${creditText(c.role, c.detail)}`)))
    : null;
  li.append(el('button', {
    class: 'tr', disabled: !extra,
    onclick: () => { extra.hidden = !extra.hidden; li.classList.toggle('open', !extra.hidden); },
  },
  el('span', {class: 'no'}, t.number),
  el('span', {}, el('span', {class: 'title'}, t.title),
    t.artist && t.artist !== albumArtist ? el('span', {class: 'artist'}, t.artist) : null,
    writers.length ? el('span', {class: 'writers'}, `Written by ${writers.join(', ')}`) : null),
  t.credits.length ? el('span', {class: 'badge'}, t.credits.length) : el('span', {}),
  el('span', {class: 'len'}, duration(t.duration))));
  if (extra) li.append(extra);
  return li;
}

// Your rating of an album, 0 to 10: tap a number to rate, the same one again
// to take it back. It weighs that artist up or down in Discover.
function ratingControl(a) {
  const wrap = el('div', {class: 'rating', role: 'group', 'aria-label': 'Your rating'});
  const draw = () => wrap.replaceChildren(
    el('span', {class: 'rating-label'}, a.rating == null ? 'Rate' : 'Rated'),
    el('div', {class: 'rating-scale'}, Array.from({length: 11}, (_, n) => el('button', {
      type: 'button',
      class: [a.rating != null && n <= a.rating ? 'fill' : '', n === a.rating ? 'on' : ''].join(' ').trim() || null,
      'aria-pressed': String(n === a.rating),
      title: n === a.rating ? 'Take the rating back' : `${n} out of 10`,
      onclick: async () => {
        const before = a.rating;
        a.rating = n === a.rating ? null : n;
        draw();
        try {
          await send('PUT', `albums/${a.id}/rating`, {rating: a.rating});
          albumsCache = null;
        } catch {
          a.rating = before;
          draw();
        }
      },
    }, n))));
  draw();
  return wrap;
}

async function pageAlbum(id) {
  const [a, rel] = await Promise.all([api(`albums/${id}`), api(`albums/${id}/related`)]);
  const year = (a.first_release || a.original_date || a.date || '').slice(0, 4);
  const hero = el('header', {class: 'hero'},
    el('div', {class: 'hero-inner'},
      el('div', {class: 'art'}, a.has_cover ? el('img', {src: coverUrl(a.id, true), alt: ''}) : noArt(a.title)),
      el('div', {class: 'text'},
        el('div', {class: 'eyebrow'}, [a.release_type || 'album', ...(a.secondary_types || []), year].filter(Boolean).join(' · ')),
        el('h1', {}, a.title),
        el('div', {class: 'byline'}, el('a', {href: personHref(a.artist_key)}, a.artist)),
        el('div', {class: 'meta'},
          a.label ? el('a', {href: albumsHref({label: a.label})}, a.label) : null,
          el('span', {}, `${plural(a.tracks, 'track')}, ${duration(a.duration)}`),
          a.genres.length ? el('span', {}, a.genres.slice(0, 3).join(', ')) : null),
        ratingControl(a),
        a.cast.length ? el('div', {class: 'chips'}, a.cast.slice(0, 7).map((p) =>
          el('a', {class: 'chip', href: personHref(p.key)}, p.person,
            el('span', {class: 'n'}, p.does[0])))) : null)));
  heroBackdrop(hero, a.has_cover ? a.id : null);

  const credits = a.credits.length
    ? a.credits.map((g) => el('div', {class: 'credit-group'}, el('h3', {}, g.group), creditPeople(g.lines).map(creditLine)))
    : [el('div', {class: 'source-note'}, a.release_mbid
      ? 'No credits yet.'
      : 'No credits.')];
  const source = {tag: 'Source: file tags', mb: 'Source: MusicBrainz'}[a.credit_source];
  const edition = a.date && a.date.slice(0, 4) !== year ? fmtDate(a.date) : null;
  const factRows = [
    ['Released', fmtDate(a.first_release || a.original_date || a.date)],
    ['This edition', edition],
    ['Label', a.label ? el('a', {href: albumsHref({label: a.label})}, a.label) : null],
    ['Catalog no.', a.catalog_number],
    ['Format', a.media ? el('a', {href: albumsHref({media: a.media})}, a.media) : null],
    ['Country', a.country],
    ['Length', `${plural(a.tracks, 'track')}, ${duration(a.duration)}`],
  ].filter(([, v]) => v);

  return [
    hero,
    a.genres.length ? el('div', {class: 'section', style: {marginTop: '8px'}}, genreChips(a.genres)) : null,
    el('div', {class: 'album-body'},
      el('section', {},
        a.about && a.about.text ? el('div', {class: 'about-block'}, el('h3', {}, 'About'),
          prose(a.about.text, a.about.url, 'Wikipedia')) : null,
        credits, source ? el('div', {class: 'source-note'}, source) : null),
      el('section', {},
        el('div', {class: 'facts-card'}, el('dl', {}, factRows.flatMap(([k, v]) => [el('dt', {}, k), el('dd', {}, v)]))),
        el('h3', {}, 'Tracks'), el('ol', {class: 'tracks'}, a.tracklist.map((t) => trackItem(t, a.artist))))),
    rel.more.length ? section(`More by ${a.artist}`, row(rel.more.map((x) => albumTile(x, x.year))), {more: personHref(a.artist_key), moreText: 'Artist'}) : null,
    vibeRow(a),
    beyondRow(a),
    rel.connections.length ? section('Connections', row(rel.connections.map((x) => {
      const t = albumTile(x);
      t.append(el('div', {class: 'via', title: x.via.join(', ')}, `via ${x.via.slice(0, 2).join(', ')}${x.via.length > 2 ? ` +${x.via.length - 2}` : ''}`));
      return t;
    }))) : null,
  ];
}

// Albums outside the library for someone who likes this one. Loads after
// the page; while the scout is still fetching some, it asks again a little later.
function beyondRow(a) {
  const slot = el('div', {});
  let tries = 0;
  const load = async () => {
    let d;
    try { d = await api(`albums/${a.id}/beyond`); } catch { return; }
    if (!slot.isConnected && tries) return;
    if (d.albums.length) {
      slot.replaceChildren(section('Beyond your library', row(d.albums.map((x) => {
        const cover = img(rgCoverUrl(x.album.id));
        const art = el('div', {class: 'art'}, cover);
        cover.addEventListener('error', () => art.append(noArt(x.album.title)));
        return el('a', {class: 'tile', href: outsideHref(x.mbid)}, art,
          el('div', {class: 't', title: x.album.title}, x.album.title),
          el('div', {class: 'a'}, [x.artist, x.album.year].filter(Boolean).join(' · ')),
          el('div', {class: 'via', title: x.why}, x.why));
      }))));
    }
    if (d.pending && d.albums.length < 12 && tries++ < 6) setTimeout(load, 20000);
  };
  load();
  return slot;
}

// ---------- the same vibe (lpdiscover/vibe.py) ----------

// An album heard beyond the library: its Bandcamp page when there is one
// (where it can be heard), else the artist's page here.
function vibeTile(x, line) {
  const art = el('div', {class: 'art'});
  if (x.cover) {
    const cover = img(x.cover);
    cover.addEventListener('error', () => art.append(noArt(x.title)));
    art.append(cover);
  } else art.append(noArt(x.title));
  const attrs = x.url ? {href: x.url, target: '_blank', rel: 'noopener'} :
    x.mbid ? {href: outsideHref(x.mbid)} : {};
  return el('a', {class: 'tile', ...attrs}, art,
    el('div', {class: 't', title: x.title}, x.title),
    el('div', {class: 'a'}, [x.artist, x.year].filter(Boolean).join(' · ')),
    line ? el('div', {class: 'via', title: line}, line) : null);
}

function vibeWhy(x, lead) {
  const words = x.words.length ? x.words.join(', ') : x.tags.slice(0, 2).join(', ');
  return [lead, words].filter(Boolean).join(': ');
}

// Rows that fill in while the vibe worker hears more: asks again a few
// times while there is little to show.
function vibeSection(path, title, render, want) {
  const slot = el('div', {});
  let tries = 0;
  const load = async () => {
    let d;
    try { d = await api(path); } catch { return; }
    if (!slot.isConnected && tries) return;
    const items = d.albums || d.artists || [];
    if (items.length) slot.replaceChildren(section(title, row(items.map(render))));
    else if (d.state && d.state.enabled) {
      slot.replaceChildren(section(title, el('p', {class: 'muted'},
        d.state.heard < 8 ? `Listening to your library first: ${d.state.heard} albums heard so far.`
          : 'Listening for albums like this beyond your library; they appear here as they are heard.')));
    }
    if (d.state && d.state.enabled && items.length < want && tries++ < 10) setTimeout(load, 30000);
  };
  load();
  return slot;
}

function vibeRow(a) {
  return vibeSection(`vibe/album/${a.id}`, 'Same vibe, not yet yours',
    (x) => vibeTile(x, vibeWhy(x, '')), 12);
}

function vibeArtists(p) {
  return vibeSection(`vibe/artist?key=${encodeURIComponent(p.key)}`, 'Bands you may like',
    (x) => vibeTile(x, vibeWhy(x, `Like ${x.closest.title}`)), 12);
}

// Someone with no photo: their records, four up, with their initials over them.
function portrait(p) {
  const covers = [...p.albums, ...p.appears_on].filter((a) => a.has_cover).map((a) => a.id);
  const pick = [...new Set(covers)].slice(-4);
  if (!pick.length) return el('div', {class: 'portrait'}, noArt(p.name));
  while (pick.length < 4) pick.push(pick[pick.length % Math.max(1, pick.length)]);
  return el('div', {class: 'portrait'},
    el('div', {class: 'quad'}, pick.map((id) => el('img', {src: coverUrl(id), alt: ''}))),
    el('span', {class: 'mono'}, initials(p.name)));
}

function lifeFacts(info) {
  if (!info) return [];
  const group = info.type === 'Group' || info.type === 'Orchestra' || info.type === 'Choir';
  const person = info.type === 'Person';
  const place = (a, b) => [a, b].filter(Boolean).join(', ');
  const begin = info.begin || info.begin_area ? el('span', {}, fmtDate(info.begin),
    info.begin_area ? el('span', {class: 'sub'}, `${info.begin ? ' in ' : ''}${info.begin_area}`) : null) : null;
  const end = info.ended ? el('span', {}, fmtDate(info.end) || 'Yes',
    info.end_area ? el('span', {class: 'sub'}, ` in ${info.end_area}`) : null) : null;
  return [
    [group ? 'Formed' : person ? 'Born' : 'Began', begin],
    [group ? 'Disbanded' : person ? 'Died' : 'Ended', end],
    ['From', info.area && info.area !== info.begin_area ? place(info.area) : null],
    ['Type', info.type && !person ? info.type : null],
  ];
}

async function pagePerson(key) {
  const p = await api(`people/${encodeURIComponent(key)}`);
  const info = p.info || null;
  const isArtist = p.albums.length > 0;
  const credited = p.appears_on.length;
  const years = (() => {
    const ys = [...p.albums, ...p.appears_on].map((a) => a.year).filter(Boolean).sort();
    return ys.length ? (ys[0] === ys[ys.length - 1] ? ys[0] : `${ys[0]}-${ys[ys.length - 1]}`) : '';
  })();
  const eyebrow = [isArtist ? 'Artist' : 'Credited', info && info.disambiguation].filter(Boolean).join(' · ');
  const meta = el('div', {class: 'meta'},
    isArtist ? el('span', {}, plural(p.albums.length, 'album')) : null,
    credited ? el('span', {}, plural(credited, 'credit')) : null,
    years ? el('span', {}, years) : null,
    p.mbid ? el('a', {href: `https://musicbrainz.org/artist/${p.mbid}`, target: '_blank', rel: 'noopener'}, 'MusicBrainz ↗') : null);

  let hero;
  if (p.image) {
    hero = el('header', {class: 'banner'}, img(photoUrl(p.key, true)),
      el('div', {}, el('div', {class: 'eyebrow'}, eyebrow), el('h1', {}, p.name), meta),
      info.image_source ? el('a', {class: 'credit-photo', href: info.image_source, target: '_blank', rel: 'noopener'}, photoCredit(info.image_source)) : null);
  } else {
    hero = el('header', {class: 'hero'},
      el('div', {class: 'hero-inner'},
        el('div', {class: 'art round'}, portrait(p)),
        el('div', {class: 'text'}, el('div', {class: 'eyebrow'}, eyebrow), el('h1', {}, p.name), meta,
          p.roles.length ? el('div', {class: 'chips'}, p.roles.slice(0, 8).map((r) =>
            el('span', {class: 'chip'}, r.role, el('span', {class: 'n'}, r.albums)))) : null)));
    heroBackdrop(hero, p.cover);
  }

  const bio = info && info.wiki && info.wiki.text;
  const factRows = [
    ...lifeFacts(info),
    ['Roles', p.roles.length ? p.roles.slice(0, 4).map((r) => r.role).join(', ') : null],
  ];
  // Only when there is something the hero does not already say.
  const about = (bio || (info && info.genres.length)) ? el('section', {class: 'about'},
    info.genres.length ? genreChips(info.genres) : null,
    el('div', {}, bio ? prose(bio, info.wiki.url, 'Wikipedia') : null),
    facts(factRows)) : null;

  return [
    hero,
    about,
    isArtist ? section('Discography', el('div', {class: 'grid'}, p.albums.map((a) => {
      const did = p.on_own[a.id];
      return albumTile(a, [a.year, did ? did.slice(0, 2).join(', ') : null].filter(Boolean).join(' · '));
    })), {count: plural(p.albums.length, 'album')}) : null,
    isArtist ? vibeArtists(p) : null,
    credited ? section(isArtist ? 'Appears on' : 'Credited on', el('div', {class: 'grid'}, p.appears_on.map((a) =>
      albumTile(a, `${a.artist} · ${a.did.slice(0, 2).join(', ')}`))), {count: plural(credited, 'album')}) : null,
    p.neighbours.length ? section('Connected', row(p.neighbours.map((n) => {
      const t = artistTile({key: n.key, name: n.name, image: n.image, cover: n.cover, albums: 0});
      const via = n.via.filter((v) => v.key !== n.key).map((v) => v.name);
      t.querySelector('.a').replaceWith(el('div', {class: 'via', title: via.join(', ')},
        via.length ? `via ${via.slice(0, 2).join(', ')}${via.length > 2 ? ` +${via.length - 2}` : ''}` : 'Worked together'));
      return t;
    })), {more: `#/discover?a=${encodeURIComponent(p.key)}`, moreText: 'Find a path'}) : null,
    p.partners.length ? section('Works most with', el('div', {class: 'people'},
      p.partners.map((x) => personCard(x, plural(x.albums, 'album') + ' together')))) : null,
  ];
}

// ---------- beyond the library ----------

const rgCoverUrl = (id) => `api/images/rg/${id}`;
const outsideHref = (mbid) => `#/outside/${mbid}`;

function compact(n) {
  if (n == null) return '';
  if (n >= 1e6) return `${(n / 1e6).toFixed(n >= 1e7 ? 0 : 1)}M`;
  if (n >= 1e3) return `${Math.round(n / 1e3)}k`;
  return String(n);
}

// Why an artist came up, as the tab asks: a shared bill, a member's other
// band, else the artists it is like.
function reason(a, view, max = 2) {
  const tour = a.shows.find((sh) => sh.small);
  if (view === 'shows' && tour) return `Played with ${tour.with.name}`;
  if ((view === 'members' || !a.because.length) && a.members.length) {
    const m = a.members[0];
    return `${m.name} of ${m.of.name}`;
  }
  const names = a.because.map((b) => b.name);
  if (!names.length) return '';
  return `Like ${names.slice(0, max).join(', ')}${names.length > max ? ` +${names.length - max}` : ''}`;
}

function outsideCard(a, view) {
  return el('a', {class: 'tile outside', href: outsideHref(a.mbid)},
    el('div', {class: 'art'},
      a.start ? img(rgCoverUrl(a.start.id)) : noArt(a.name),
      a.image ? el('div', {class: 'face'}, img(photoUrl(a.mbid))) : null),
    el('div', {class: 't', title: a.name}, a.name),
    el('div', {class: 'via', title: a.because.map((b) => b.name).join(', ')}, reason(a, view)),
    el('div', {class: 'a'}, [a.genres.slice(0, 2).join(', '),
      a.listeners != null ? `${compact(a.listeners)} listeners` : null].filter(Boolean).join(' · ')));
}

function forYou(rec, params, base) {
  const view = params.get('view') || '';
  const genre = params.get('genre') || '';
  const href = (next) => {
    const q = new URLSearchParams({view, genre, ...next});
    for (const [k, v] of [...q]) if (!v) q.delete(k);
    return `${base}${q.toString() ? `?${q}` : ''}`;
  };
  const tabs = el('div', {class: 'tabs'},
    [['', 'All'], ['lesser', 'Lesser known'], ['shows', 'Touring mates'], ['members', 'Side projects']].map(([v, label]) =>
      el('a', {href: href({view: v}), class: view === v ? 'on' : ''}, label)));
  const chips = rec.genres.length ? el('div', {class: 'genre-filter'},
    rec.genres.slice(0, 16).map((g) => el('a', {class: `chip${g === genre ? ' on' : ''}`,
      href: href({genre: g === genre ? '' : g})}, g))) : null;
  return el('section', {class: 'section'},
    el('div', {class: 'section-head'}, el('h2', {}, 'For you'), tabs),
    chips,
    rec.artists.length ? el('div', {class: 'grid'}, rec.artists.map((a) => outsideCard(a, view)))
      : el('div', {class: 'empty small'}, rec.candidates ? 'None yet.' : 'Still looking.'));
}

async function pageOutside(mbid) {
  const [a, artists] = await Promise.all([api(`outside/${mbid}`), api('artists')]);
  const inLib = new Map(artists.map((x) => [x.key, x]));
  const info = a.info || {};
  const years = a.begin ? `${a.begin.slice(0, 4)}${a.end ? `-${a.end.slice(0, 4)}` : ''}` : '';
  const meta = el('div', {class: 'meta'},
    a.area ? el('span', {}, a.area) : null,
    years ? el('span', {}, years) : null,
    a.listeners != null ? el('span', {}, `${compact(a.listeners)} listeners`) : null);
  const eyebrow = [a.type || 'Artist', a.disambiguation].filter(Boolean).join(' · ');
  const links = el('div', {class: 'listen'}, a.links.map((l) =>
    el('a', {class: 'listen-link', href: l.url, target: '_blank', rel: 'noopener'}, l.name)));
  let hero;
  if (a.image) {
    hero = el('header', {class: 'banner'}, img(photoUrl(a.mbid, true)),
      el('div', {}, el('div', {class: 'eyebrow'}, eyebrow), el('h1', {}, a.name), meta, links),
      info.image_source ? el('a', {class: 'credit-photo', href: info.image_source, target: '_blank', rel: 'noopener'}, photoCredit(info.image_source)) : null);
  } else {
    hero = el('header', {class: 'hero'},
      el('div', {class: 'hero-inner'},
        el('div', {class: 'art'}, a.start ? img(rgCoverUrl(a.start.id)) : noArt(a.name)),
        el('div', {class: 'text'}, el('div', {class: 'eyebrow'}, eyebrow), el('h1', {}, a.name), meta, links)));
    if (a.start) {
      const url = rgCoverUrl(a.start.id);
      const bd = el('div', {class: 'backdrop', style: {backgroundImage: `url("${url}")`}});
      hero.prepend(bd);
      const probe = new Image();
      probe.onload = () => bd.classList.add('on');
      probe.src = url;
      tintFrom(url, hero);
    }
  }
  const bio = a.wiki && a.wiki.text;
  const about = (bio || a.genres.length) ? el('section', {class: 'about'},
    a.genres.length ? genreChips(a.genres) : null,
    el('div', {}, bio ? prose(bio, a.wiki.url, 'Wikipedia') : null),
    facts(lifeFacts(info))) : null;
  const albumTileOut = (x) => {
    const t = el('a', {class: 'tile', href: `https://musicbrainz.org/release-group/${x.id}`, target: '_blank', rel: 'noopener'},
      el('div', {class: 'art'}, img(rgCoverUrl(x.id)), noArt(x.title)),
      a.start && x.id === a.start.id ? el('div', {class: 'when'}, 'Start here') : null,
      el('div', {class: 't', title: x.title}, x.title),
      el('div', {class: 'a'}, [x.year, x.type === 'ep' ? 'EP' : null].filter(Boolean).join(' · ')));
    return t;
  };
  const full = a.albums.filter((x) => x.type === 'album');
  const eps = a.albums.filter((x) => x.type === 'ep');
  const because = a.because.map((b) => inLib.get(b.key)).filter(Boolean);
  return [
    hero,
    about,
    full.length ? section('Albums', el('div', {class: 'grid'}, full.map(albumTileOut)), {count: plural(full.length, 'album')}) : null,
    eps.length ? section('EPs', el('div', {class: 'grid'}, eps.map(albumTileOut))) : null,
    a.shows.length ? section('Shared bills', el('div', {class: 'bills'}, a.shows.map((sh) =>
      el('a', {class: 'bill', href: personHref(sh.with.key)},
        el('span', {class: 'd'}, fmtDate(sh.date)),
        el('span', {class: 'e'}, sh.name),
        el('span', {class: 'w'}, `with ${sh.with.name}`))))) : null,
    a.members.length ? section('Members you know', el('div', {class: 'people'},
      a.members.map((m) => personCard({key: m.key, person: m.name}, `${m.of.name}`)))) : null,
    because.length ? section('Because you have', row(because.map(artistTile))) : null,
  ];
}

// ---------- discover ----------

// A face for someone in a chain: their photo, else their newest cover, else
// their initials.
function face(n) {
  if (n.image) return avatar(n.name, n.key);
  if (n.cover) return el('div', {class: 'avatar'}, img(coverUrl(n.cover)));
  return avatar(n.name);
}

// A chain of people from one artist to another: faces, and between each two
// the album that joins them.
function chainView(c) {
  const parts = [];
  c.nodes.forEach((n, i) => {
    if (i) {
      const l = c.links[i - 1];
      parts.push(el('a', {class: 'hop', href: albumHref(l.album.id), title: `${l.album.title} · ${l.album.artist}`},
        el('div', {class: 'hop-line'}),
        el('div', {class: 'hop-art'}, l.album.has_cover ? img(coverUrl(l.album.id)) : noArt(l.album.title)),
        el('div', {class: 'hop-role'}, l.roles.slice(0, 2).join(', ')),
        el('div', {class: 'hop-title'}, l.album.title)));
    }
    parts.push(el('a', {class: `node${n.artist ? ' artist' : ''}`, href: personHref(n.key)},
      face(n), el('div', {class: 'name'}, n.name)));
  });
  const first = c.nodes[0], last = c.nodes[c.nodes.length - 1];
  return el('div', {class: 'chain-card'},
    el('div', {class: 'chain-head'}, el('b', {}, first.name), el('span', {class: 'to'}, '→'), el('b', {}, last.name),
      el('span', {class: 'n'}, plural(c.links.length, 'step'))),
    el('div', {class: 'chain'}, parts));
}

function connectorCard(t) {
  const covers = t.albums.slice(0, 5);
  return el('a', {class: 'connector', href: personHref(t.key)},
    el('div', {class: 'connector-covers'}, covers.map((a) =>
      el('div', {class: 'c', title: `${a.artist}: ${a.title}`}, a.has_cover ? img(coverUrl(a.id)) : noArt(a.title)))),
    el('div', {class: 'connector-who'},
      avatar(t.name, t.image ? t.key : null, 46),
      el('div', {},
        el('div', {class: 'name'}, t.name),
        el('div', {class: 'does'}, [plural(t.artists, 'artist'), t.roles.join(', ')].filter(Boolean).join(' · ')))),
    el('div', {class: 'connector-artists'}, t.albums.map((a) => a.artist).join(', ')));
}

function pathFinder(linked, from, to, found) {
  const byName = new Map(linked.map((x) => [x.name.toLowerCase(), x.key]));
  const nameOf = new Map(linked.map((x) => [x.key, x.name]));
  const list = el('datalist', {id: 'linked'}, linked.map((x) => el('option', {value: x.name})));
  const a = el('input', {type: 'text', list: 'linked', placeholder: 'From', value: nameOf.get(from) || '', spellcheck: 'false'});
  const b = el('input', {type: 'text', list: 'linked', placeholder: 'To', value: nameOf.get(to) || '', spellcheck: 'false'});
  const go = (e) => {
    e.preventDefault();
    const ka = byName.get(a.value.trim().toLowerCase()), kb = byName.get(b.value.trim().toLowerCase());
    if (!ka) return a.focus();
    if (!kb) return b.focus();
    location.hash = `#/discover?${new URLSearchParams({a: ka, b: kb})}`;
  };
  const swap = el('button', {type: 'button', class: 'swap', 'aria-label': 'Swap', onclick: () => { [a.value, b.value] = [b.value, a.value]; }},
    icon('M7 7h11l-3-3M17 17H6l3 3'));
  let result = null;
  if (from && to) {
    result = found ? chainView(found)
      : el('div', {class: 'empty small'}, `Nothing joins ${nameOf.get(from) || 'them'} and ${nameOf.get(to) || 'them'} yet.`);
  }
  return el('div', {},
    el('form', {class: 'finder', onsubmit: go}, list, a, swap, b, el('button', {class: 'go', type: 'submit'}, 'Find')),
    result);
}

async function pageDiscover(params) {
  const from = params.get('a'), to = params.get('b');
  const view = params.get('view'), genre = params.get('genre');
  const rq = new URLSearchParams({limit: 60});
  if (view === 'lesser') rq.set('lesser', 'true');
  if (view === 'members' || view === 'shows') rq.set('source', view);
  if (genre) rq.set('genre', genre);
  const [rec, d, linked, found] = await Promise.all([
    api(`recommended?${rq}`), api('discover'), api('linked'),
    from && to ? api(`path?${new URLSearchParams({a: from, b: to})}`) : null]);
  return [
    el('div', {class: 'page-title'}, el('h1', {}, 'Discover')),
    forYou(rec, params, '#/discover'),
    el('div', {class: 'divider'}, el('span', {}, 'In your library')),
    section('Find a path', pathFinder(linked, from, to, found)),
    d.paths.length ? section('Paths', el('div', {class: 'chains'}, d.paths.map(chainView)),
      {moreText: 'Shuffle', more: `#/discover?r=${Date.now()}`}) : null,
    d.threads.length ? section('Connectors', el('div', {class: 'connectors'}, d.threads.map(connectorCard))) : null,
    d.this_week.length ? section('Released this week', row(d.this_week.map((a) =>
      albumTile(a, `${a.artist} · ${a.year}`, `${plural(a.years, 'year')} ago`)))) : null,
  ];
}

async function pageSearch(q) {
  const needle = q.toLowerCase();
  const [albums, artists, people] = await Promise.all([
    allAlbums(), api('artists'), api(`people?q=${encodeURIComponent(q)}&limit=24`)]);
  const hit = (s) => (s || '').toLowerCase().includes(needle);
  const foundArtists = artists.filter((a) => hit(a.name));
  const foundAlbums = albums.filter((a) => hit(a.title) || hit(a.artist) || hit(a.label));
  const artistNames = new Set(foundArtists.map((a) => a.name));
  const foundPeople = people.filter((p) => !artistNames.has(p.person));
  if (!foundArtists.length && !foundAlbums.length && !foundPeople.length) {
    return [el('div', {class: 'empty'}, `No results for “${q}”.`)];
  }
  return [
    el('div', {class: 'page-title'}, el('h1', {}, `“${q}”`)),
    foundArtists.length ? section('Artists', row(foundArtists.slice(0, 24).map(artistTile))) : null,
    foundAlbums.length ? section('Albums', el('div', {class: 'grid'}, foundAlbums.slice(0, 60).map((a) => albumTile(a))),
      {count: plural(foundAlbums.length, 'album')}) : null,
    foundPeople.length ? section('People', el('div', {class: 'people'},
      foundPeople.map((p) => personCard(p, p.roles.slice(0, 3).join(', '), p.albums)))) : null,
  ];
}

// ---------- status ----------

function meter(label, done, total) {
  return [el('div', {}, `${label} ${num(done)} / ${num(total)}`),
    el('div', {class: 'meter'}, el('i', {style: {width: `${(100 * done) / total}%`}}))];
}

async function loadStatus() {
  try {
    const s = await api('status');
    const mb = s.musicbrainz;
    const parts = [el('div', {}, `${num(s.albums)} albums · ${num(s.tracks)} tracks`)];
    if (s.scan && s.scan.running) parts.push(el('div', {}, 'Scanning…'));
    if (mb && mb.total && mb.done + mb.failed < mb.total) parts.push(...meter('Credits', mb.done + mb.failed, mb.total));
    const inf = mb && mb.info;
    if (inf && inf.total && inf.done + inf.failed < inf.total) parts.push(...meter('Info', inf.done + inf.failed, inf.total));
    const sc = s.scout;
    if (sc && sc.stage && sc.total) parts.push(...meter('Discover', sc.done, sc.total));
    sideStatus.replaceChildren(...parts);
  } catch {
    sideStatus.textContent = 'API unreachable';
  }
}

// ---------- theme ----------

const systemLight = matchMedia('(prefers-color-scheme: light)');

function applyTheme() {
  const saved = localStorage.getItem('theme');
  const theme = saved || (systemLight.matches ? 'light' : 'dark');
  document.documentElement.dataset.theme = theme;
  for (const b of document.querySelectorAll('[data-theme-choice]')) {
    b.classList.toggle('on', b.dataset.themeChoice === (saved || 'system'));
  }
  const flip = document.getElementById('theme-flip');
  const names = { system: 'Theme: follow the system', light: 'Theme: light', dark: 'Theme: dark' };
  flip.dataset.choice = saved || 'system';
  flip.title = names[flip.dataset.choice];
  flip.setAttribute('aria-label', names[flip.dataset.choice]);
}

// The phone's button: system, then light, then dark, then back.
document.getElementById('theme-flip').addEventListener('click', () => {
  const next = { system: 'light', light: 'dark', dark: 'system' }[localStorage.getItem('theme') || 'system'];
  if (next === 'system') localStorage.removeItem('theme');
  else localStorage.setItem('theme', next);
  applyTheme();
});

for (const b of document.querySelectorAll('[data-theme-choice]')) {
  b.addEventListener('click', () => {
    if (b.dataset.themeChoice === 'system') localStorage.removeItem('theme');
    else localStorage.setItem('theme', b.dataset.themeChoice);
    applyTheme();
  });
}
systemLight.addEventListener('change', applyTheme);
applyTheme();

// ---------- routing ----------

const pages = {
  '': pageHome,
  albums: pageAlbums,
  artists: pageArtists,
  genres: pageGenres,
  people: pagePeople,
  labels: pageLabels,
  discover: pageDiscover,
};

// Scroll memory. Pages are built after an await, so the browser's own
// restoration runs against an empty page; take it over. Every history entry
// gets an id in history.state, scrolling records the position for the entry
// on screen, and Back or Forward (an entry that already has an id) returns to
// it. A new navigation has no id yet and starts at the top. Positions live in
// memory, copied to sessionStorage so a reload keeps them.
history.scrollRestoration = 'manual';
const scrolls = new Map(JSON.parse(sessionStorage.getItem('scrolls') || '[]'));
let shownEntry = null;                        // id of the entry on screen
addEventListener('scroll', () => {
  if (shownEntry) scrolls.set(shownEntry, window.scrollY);
}, {passive: true});
addEventListener('pagehide', () => {
  sessionStorage.setItem('scrolls', JSON.stringify([...scrolls].slice(-100)));
});

function entryId() {
  let id = history.state?.entry;
  if (!id) {
    id = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
    history.replaceState({...history.state, entry: id}, '');
  }
  return id;
}

// The page may not yet be tall enough to reach the saved spot (late layout):
// retry for up to a second, but only while it is still too short, so a
// reader who starts scrolling is never pulled back.
function restoreScroll(y) {
  const entry = shownEntry;
  const until = performance.now() + 1000;
  const tooShort = () => document.documentElement.scrollHeight - innerHeight < y - 1;
  const step = () => {
    window.scrollTo(0, y);
    if (tooShort() && performance.now() < until) {
      requestAnimationFrame(() => { if (shownEntry === entry && tooShort()) step(); });
    }
  };
  step();
}

async function render() {
  const hash = location.hash.replace(/^#\/?/, '');
  shownEntry = null;                          // pause recording while the page changes
  route = hash;
  const [path, query] = hash.split('?');
  const [name, arg] = [path.split('/')[0], decodeURIComponent(path.split('/').slice(1).join('/'))];
  const params = new URLSearchParams(query || '');
  for (const a of document.querySelectorAll('.nav')) {
    const r = a.dataset.route;
    a.classList.toggle('on', r === name || (r === 'albums' && name === 'album') || (r === 'people' && name === 'person') || (r === 'discover' && name === 'outside'));
  }
  if (name !== 'search' && document.activeElement !== search) search.value = '';
  let content;
  try {
    if (name === 'album') content = await pageAlbum(arg);
    else if (name === 'person') content = await pagePerson(arg);
    else if (name === 'search') content = await pageSearch(arg);
    else if (name === 'outside') content = await pageOutside(arg);
    else content = await (pages[name] || pageHome)(params);
  } catch (e) {
    content = [el('div', {class: 'empty'}, `Could not load this page (${e.message}).`)];
  }
  if (route !== hash) return;                 // a newer navigation won
  view.replaceChildren(...[content].flat().filter(Boolean));
  view.style.animation = 'none';
  void view.offsetWidth;
  view.style.animation = '';
  const id = entryId();
  const saved = scrolls.get(id);
  shownEntry = id;
  if (saved !== undefined) restoreScroll(saved);
  else if (name !== 'albums' || !params.toString()) window.scrollTo(0, 0);
}

let searchTimer = null;
search.addEventListener('input', () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    const q = search.value.trim();
    const target = q ? `#/search/${encodeURIComponent(q)}` : '#/';
    if (location.hash !== target) history.replaceState(null, '', target);
    render();
  }, 180);
});
search.addEventListener('keydown', (e) => { if (e.key === 'Escape') { search.value = ''; search.dispatchEvent(new Event('input')); } });

window.addEventListener('hashchange', render);
render();
loadStatus();
setInterval(loadStatus, 5000);

// ---------- offline ----------

if ('serviceWorker' in navigator && location.protocol !== 'file:') {
  addEventListener('load', () => navigator.serviceWorker.register('sw.js').catch(() => {}));
}
