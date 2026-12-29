'use strict';
/* Coffee Shop POS. All data lives in this browser (IndexedDB).
   Money is stored as whole hundredths, so 3.50 is 350. */

const $ = s => document.querySelector(s);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const uid = () => Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
const sum = (a, f) => a.reduce((t, x) => t + f(x), 0);

/* ---------- database ---------- */
const STORES = ['kv', 'orders', 'voids', 'closings'];
let db;
function openDb() {
  return new Promise((ok, no) => {
    const r = indexedDB.open('coffee-pos', 1);
    r.onupgradeneeded = () => {
      const d = r.result;
      d.createObjectStore('kv');
      for (const n of ['orders', 'voids']) {
        const s = d.createObjectStore(n, { keyPath: 'id' });
        s.createIndex('at', 'at');
        s.createIndex('shift', 'shift');
      }
      d.createObjectStore('closings', { keyPath: 'id' });
    };
    r.onsuccess = () => ok(r.result);
    r.onerror = () => no(r.error);
  });
}
// Everything done inside fn is saved together or not at all.
function write(fn) {
  return new Promise((ok, no) => {
    const t = db.transaction(STORES, 'readwrite');
    t.oncomplete = () => ok();
    t.onerror = t.onabort = () => no(t.error || new Error('Could not save'));
    fn(n => t.objectStore(n));
  });
}
function read(store, range, index) {
  return new Promise((ok, no) => {
    const s = db.transaction(store).objectStore(store);
    const r = (index ? s.index(index) : s).getAll(range);
    r.onsuccess = () => ok(r.result);
    r.onerror = () => no(r.error);
  });
}
function getKv(k) {
  return new Promise((ok, no) => {
    const r = db.transaction('kv').objectStore('kv').get(k);
    r.onsuccess = () => ok(r.result);
    r.onerror = () => no(r.error);
  });
}

/* ---------- state ---------- */
const DEFAULTS = { shop: 'My Coffee Shop', info: '', footer: 'Thank you, see you soon!', cur: '$', dec: 2, tax: 0, taxIn: true, cur2: '', rate: 0, pin: '', paper: 80, autoPrint: true,
  cols: 0, colsPhone: 3, size: 'm', icons: true, prices: true, side: 'right', theme: 'green',
  cats: [], addons: [], compWhy: ['Regular customer', 'Staff', 'Owner', 'Apology'], voidWhy: ['Wrong order', 'Customer changed mind', 'Quality problem', 'Test'],
  discs: [5, 10, 15, 20, 50], notes: [500, 1000, 2000, 5000, 10000] };
const THEMES = { green: ['Green', '#17352f', '#0b7a5b'], coffee: ['Coffee', '#3b2418', '#8a4b20'], navy: ['Navy', '#16294a', '#1f5fae'], wine: ['Wine red', '#4a1626', '#a02848'], black: ['Black', '#1c1c1c', '#3d3d3d'] };
const ICONS = ['☕', '🍵', '🧋', '🥤', '🧊', '🍊', '🍋', '💧', '🥛', '🍫', '🥐', '🍪', '🧁', '🍩', '🍰', '🥪', '🥗', '🍟', '🍦', '⭐'];
const SAMPLE = [
  ['Espresso', 'Hot drinks', 200], ['Americano', 'Hot drinks', 250], ['Cappuccino', 'Hot drinks', 350], ['Latte', 'Hot drinks', 350], ['Tea', 'Hot drinks', 200],
  ['Iced latte', 'Cold drinks', 400], ['Iced tea', 'Cold drinks', 300], ['Orange juice', 'Cold drinks', 350], ['Water', 'Cold drinks', 100],
  ['Croissant', 'Snacks', 250], ['Cookie', 'Snacks', 150], ['Muffin', 'Snacks', 275], ['Chips', 'Snacks', 150]
].map(([name, cat, price]) => ({ id: uid(), name, cat, price, on: true, opts: cat === 'Snacks' || name === 'Water' ? [] : [{ name: 'Large', price: 100 }] }));
const COLORS = ['#f6dcc3', '#cfe5f2', '#f7e8a9', '#d5e8c8', '#ecd6e8', '#d9dcf3', '#f5cfcb', '#cdeae3'];

let S = { ...DEFAULTS }, items = [], tickets = [], shift = null;
let tab = 'sell', cat = '', cartUp = false;
let sel = '', cleared = null, lastPaid = null; // the line that add-ons go to, the last cleared order, the last sale
const ADDONS = '+addons'; // the Add-ons section, next to the categories
const blank = () => ({ id: uid(), name: '', lines: [], disc: null });
let cart = blank();

/* ---------- money ---------- */
const step = () => (S.dec === 0 ? 100 : 1);
const rnd = n => Math.round(n / step()) * step();
const num = n => (n / 100).toLocaleString('en-US', { minimumFractionDigits: S.dec, maximumFractionDigits: S.dec });
const fmt = n => (n < 0 ? '-' : '') + S.cur + (S.cur.length > 1 ? ' ' : '') + num(Math.abs(n));
const fmt2 = n => (S.cur2 && S.rate > 0 ? S.cur2 + ' ' + Math.round(n / 100 * S.rate).toLocaleString('en-US') : '');
const plain = n => (n / 100).toFixed(S.dec);
function money(v) { // text -> hundredths, or null when it is not a valid amount
  let t = String(v ?? '').trim().replace(/\s/g, '');
  if (/^\d+,\d{1,2}$/.test(t)) t = t.replace(',', '.');
  t = t.replace(/,/g, '');
  if (!/^(\d+\.?\d*|\.\d+)$/.test(t)) return null;
  const n = rnd(Math.round(+t * 100));
  return Number.isSafeInteger(n) ? n : null;
}
function totals(o) {
  const gross = sum(o.lines, l => l.price * l.qty);
  const comp = sum(o.lines, l => (l.comp ? l.price * l.qty : 0));
  const sub = gross - comp;
  const disc = o.disc ? Math.min(sub, o.disc.pct ? rnd(sub * o.disc.pct / 100) : o.disc.amt) : 0;
  const after = sub - disc, r = S.tax / 100;
  const tax = rnd(S.taxIn ? after - after / (1 + r) : after * r);
  return { gross, comp, disc, tax, total: S.taxIn ? after : after + tax };
}

/* ---------- small UI helpers ---------- */
let toastT;
function toast(m, ms = 2600) {
  $('#toast').textContent = m; $('#toast').classList.add('on');
  clearTimeout(toastT); toastT = setTimeout(() => $('#toast').classList.remove('on'), ms);
}
const time = t => new Date(t).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });

// Shows a form in a dialog. check(data) returns a value to finish, or throws text to show.
function ask(title, body, check = () => true, okText = 'OK', ready) {
  return new Promise(done => {
    const d = $('#dlg');
    d.innerHTML = `<form><h2>${esc(title)}</h2>${body}<p class="err" role="alert"></p><div class="end"><button type="button" class="x">Cancel</button><button class="go">${esc(okText)}</button></div></form>`;
    const f = d.querySelector('form');
    let out = null;
    f.onsubmit = e => {
      e.preventDefault();
      try { out = check(new FormData(f), f); d.close(); }
      catch (err) { f.querySelector('.err').textContent = typeof err === 'string' ? err : 'Something went wrong'; if (typeof err !== 'string') console.error(err); }
    };
    f.querySelector('.x').onclick = () => d.close();
    f.oninput = () => { f.querySelector('.err').textContent = ''; };
    f.onclick = e => {
      const c = e.target.closest('[data-fill]');
      if (c) { const i = f.elements[c.dataset.to]; i.value = c.dataset.fill; i.dispatchEvent(new Event('input', { bubbles: true })); }
    };
    d.onclose = () => { d.onclose = null; done(out); };
    d.showModal();
    if (ready) ready(f);
  });
}
const confirmBox = (t, m, ok) => ask(t, `<p>${esc(m)}</p>`, () => true, ok);
async function manager() {
  if (!S.pin) return true;
  return !!(await ask('Manager PIN', '<label>PIN<input name="p" type="password" inputmode="numeric" autocomplete="off" autofocus></label>',
    d => { if (d.get('p') !== S.pin) throw 'Wrong PIN'; return true; }));
}
const reasonField = list => `<div class="chips">${list.map(r => `<button type="button" data-to="reason" data-fill="${esc(r)}">${esc(r)}</button>`).join('')}</div><label>Reason<input name="reason" maxlength="80" autocomplete="off"></label>`;
const reasonOf = d => { const r = d.get('reason').trim(); if (!r) throw 'Choose or type a reason'; return r; };
const qtyField = max => (max > 1 ? `<label>How many? (1 to ${max})<input name="qty" type="number" min="1" max="${max}" value="1"></label>` : '');
const qtyOf = (d, max) => { if (max < 2) return 1; const q = +d.get('qty'); if (!Number.isInteger(q) || q < 1 || q > max) throw `Enter a number from 1 to ${max}`; return q; };

/* ---------- screens ---------- */
let drawId = 0;
async function draw() {
  const id = ++drawId;
  applyLook();
  $('#shop').textContent = S.shop;
  $('#openCount').textContent = tickets.length || '';
  document.querySelectorAll('nav button').forEach(b => b.classList.toggle('on', b.dataset.v === tab));
  const html = await SCREENS[tab]();
  if (id !== drawId) return;
  const g = $('.left .grid')?.scrollTop || 0, ls = $('.lines')?.scrollTop || 0;
  $('#main').innerHTML = html;
  if ($('.left .grid')) $('.left .grid').scrollTop = g;
  if ($('.lines')) $('.lines').scrollTop = ls;
}
// Every category in the owner's order, then any the owner has not arranged yet.
const allCats = () => {
  const known = S.cats.map(c => c.name);
  return [...S.cats, ...[...new Set(items.map(i => i.cat))].filter(n => !known.includes(n)).map((name, k) => ({ name, icon: '', color: COLORS[(known.length + k) % COLORS.length] }))];
};
const cats = () => allCats().map(c => c.name).filter(n => items.some(i => i.cat === n));
const catNames = () => allCats().map(c => c.name); // new, still empty ones included
const colorOf = n => allCats().find(c => c.name === n)?.color || COLORS[0];
const iconOf = i => i.icon || allCats().find(c => c.name === i.cat)?.icon || '';
const addonsFor = i => S.addons.filter(g => (!g.cats.length && !g.items.length) || g.cats.includes(i.cat) || g.items.includes(i.id));
const groupsOf = i => (i ? [...(i.opts.length ? [{ id: 'own', name: 'Sizes and extras', opts: i.opts }] : []), ...addonsFor(i)] : []);
const lineGroups = l => (l && !l.saved ? groupsOf(items.find(i => i.id === l.item)) : []);
// Lines made before add-ons became buttons only know the names of their choices.
const picksOf = l => l.picks || l.opts.map(n => {
  for (const g of lineGroups(l)) { const o = g.opts.find(x => x.name === n); if (o) return { g: g.id, ...o }; }
  return { g: '', name: n, price: 0 };
});
const activeLine = () => cart.lines.find(l => l.id === sel) || cart.lines.at(-1);
function addonSection() {
  const l = activeLine(), say = t => `<p class="empty">${t}</p>`;
  if (!l) return say('Tap a drink or snack first, then choose its add-ons here.');
  if (l.saved) return say(`${esc(l.name)} is already saved in this open order. Tap + on it to add another one.`);
  const gs = lineGroups(l), picks = picksOf(l);
  if (!gs.length) return say(`${esc(l.name)} has no add-ons. You can add some in Settings, Add-ons.`);
  return `<div class="addons"><h2>${esc(lineName(l))}</h2>${gs.map(g => `<h3>${esc(g.name)}</h3><div class="grid">${g.opts.map((o, k) => {
    const on = picks.some(p => p.g === g.id && p.name === o.name);
    return `<button class="item ${on ? 'on' : ''}" data-a="opt" data-v="${esc(`${l.id}|${g.id}|${k}`)}" aria-pressed="${on}"><b>${on ? '✓ ' : ''}${esc(o.name)}</b><span>${o.price ? '+' + fmt(o.price) : 'Free'}</span></button>`;
  }).join('')}</div>`).join('')}</div>`;
}
// "Large 1.00" on each line -> [{ name: 'Large', price: 100 }]
const parseOpts = text => text.split('\n').map(x => x.trim()).filter(Boolean).map(x => {
  const m = x.match(/^(.+?)\s+\+?([\d.,]+)$/), p = m ? money(m[2]) : 0;
  if (p === null) throw `Check the price in "${x}"`;
  return { name: m ? m[1] : x, price: p };
});
const optsText = o => esc(o.map(x => `${x.name} ${plain(x.price)}`).join('\n'));
const iconField = v => `<label>Icon<small>Tap one, or type any emoji</small><input name="icon" maxlength="12" autocomplete="off" value="${esc(v || '')}"></label><div class="chips icons">${ICONS.map(i => `<button type="button" data-to="icon" data-fill="${i}">${i}</button>`).join('')}</div>`;
function applyLook() {
  const st = document.documentElement.style, t = THEMES[S.theme] || THEMES.green;
  st.setProperty('--deep', t[1]); st.setProperty('--go', t[2]);
  $('meta[name=theme-color]').content = t[1];
  st.setProperty('--cols', S.cols ? `repeat(${S.cols},minmax(0,1fr))` : 'repeat(auto-fill,minmax(132px,1fr))');
  st.setProperty('--colsPhone', `repeat(${S.colsPhone},minmax(0,1fr))`);
  st.setProperty('--tile', { s: '64px', m: '92px', l: '128px' }[S.size]);
  st.setProperty('--tileText', { s: '15px', m: '16px', l: '19px' }[S.size]);
}
const lineName = l => l.name + (l.opts?.length ? ' + ' + l.opts.join(', ') : '');

const SCREENS = {
  sell() {
    if (cat !== ADDONS && !catNames().includes(cat)) cat = cats()[0] || catNames()[0] || '';
    const show = items.filter(i => i.on && i.cat === cat);
    const t = totals(cart), n = sum(cart.lines, l => l.qty), none = !n;
    return `<div class="sell ${S.side === 'left' ? 'flip' : ''}"><section class="left">
      <div class="cats">${catNames().map(c => `<button data-a="cat" data-v="${esc(c)}" class="${c === cat ? 'on' : ''}">${S.icons ? esc(allCats().find(x => x.name === c).icon) + ' ' : ''}${esc(c)}</button>`).join('')}<button data-a="cat" data-v="${ADDONS}" class="${cat === ADDONS ? 'on' : ''}">＋ Add-ons</button></div>
      ${cat === ADDONS ? addonSection() : `<div class="grid">${show.map(i => `<button class="item" style="--c:${esc(colorOf(i.cat))}" data-a="add" data-v="${esc(i.id)}">${S.icons && iconOf(i) ? `<i>${esc(iconOf(i))}</i>` : ''}<b>${esc(i.name)}</b>${S.prices ? `<span>${fmt(i.price)}</span>` : ''}</button>`).join('') || `<p class="empty" style="grid-column:1/-1">Nothing here yet.<br><br><button class="go" data-a="addMany" data-v="${esc(cat)}">Add items</button></p>`}</div>`}
      <button id="showCart" class="go" data-a="cartUp">View order (${n}) · ${fmt(t.total)}</button>
    </section>
    <section class="cart ${cartUp ? 'up' : ''}">
      <div class="row"><button id="hideCart" data-a="cartUp">Back</button><b class="sp">${cart.name ? esc(cart.name) : 'New order'}</b><button data-a="clear" ${none ? 'disabled' : ''}>${cart.lines.some(l => l.saved) ? 'Void order' : 'Clear'}</button></div>
      <div class="lines">${cart.lines.map(l => `<div class="ln ${l === activeLine() ? 'sel' : ''}"><div class="t"><span>${l.qty} × ${esc(lineName(l))}</span><span class="num">${fmt(l.comp ? 0 : l.price * l.qty)}</span></div>
        ${l.note ? `<div class="mute">${esc(l.note)}</div>` : ''}${l.comp ? `<div class="tag">Complimentary: ${esc(l.comp)}</div>` : ''}
        <div class="row"><button data-a="less" data-v="${l.id}" aria-label="One less">−</button><button data-a="more" data-v="${l.id}" aria-label="One more" ${l.comp ? 'disabled' : ''}>+</button><button data-a="note" data-v="${l.id}">Note</button><button data-a="comp" data-v="${l.id}">${l.comp ? 'Undo free' : 'Free'}</button><button class="bad" data-a="void" data-v="${l.id}">${l.saved ? 'Void' : 'Remove'}</button>${lineGroups(l).length ? `<button data-a="sel" data-v="${l.id}">Add-ons</button>` : ''}</div></div>`).join('') || `${lastPaid ? `<div class="paid" role="status"><b>Order ${lastPaid.id} paid</b>${lastPaid.change ? `<span>Change to give</span><strong>${fmt(lastPaid.change)}</strong>` : ''}</div>` : ''}<p class="empty">Tap an item to start the order.${cleared ? '<br><br><button data-a="undo">Bring back cleared order</button>' : ''}</p>`}</div>
      <div class="tot">${t.comp || t.disc || (S.tax && !S.taxIn) ? `<p><span>Subtotal</span><span>${fmt(t.gross)}</span></p>` : ''}
        ${t.comp ? `<p><span>Complimentary</span><span>${fmt(-t.comp)}</span></p>` : ''}
        ${t.disc ? `<p><span>Discount${cart.disc.pct ? ` ${cart.disc.pct}%` : ''}</span><span>${fmt(-t.disc)}</span></p>` : ''}
        ${S.tax ? `<p><span>Tax ${S.tax}%${S.taxIn ? ' (included)' : ''}</span><span>${fmt(t.tax)}</span></p>` : ''}
        <p class="big"><span>Total</span><span>${fmt(t.total)}</span></p>${fmt2(t.total) ? `<p class="mute"><span></span><span>${esc(fmt2(t.total))}</span></p>` : ''}</div>
      <div class="acts"><button data-a="disc" ${none ? 'disabled' : ''}>Discount</button><button data-a="compAll" ${none ? 'disabled' : ''}>All free</button><button data-a="bill">${none ? 'Print last' : 'Print bill'}</button>
        <button class="go" data-a="pay" ${none ? 'disabled' : ''}>Pay ${fmt(t.total)}</button><button style="grid-column:1/-1" data-a="hold" ${none ? 'disabled' : ''}>Save as open order</button></div>
    </section></div>`;
  },
  open() {
    return `<div class="page"><h2>Open orders</h2><div class="box">${tickets.length ? `<table><tr><th>Name or table</th><th>Items</th><th class="num">Total</th><th></th></tr>${tickets.map(t => `<tr><td><b>${esc(t.name)}</b><div class="mute">${time(t.at)}</div></td><td>${t.lines.map(l => `${l.qty} × ${esc(l.name)}`).join(', ')}</td><td class="num">${fmt(totals(t).total)}</td><td class="num"><button class="go" data-a="resume" data-v="${t.id}">Open</button></td></tr>`).join('')}</table>` : '<p class="empty">No open orders. Use "Save as open order" for customers who pay later.</p>'}</div></div>`;
  },
  async orders() {
    const list = (await inRange()).sort((a, b) => b.id - a.id);
    return `<div class="page"><h2>Paid orders</h2>${rangePicker()}<div class="box">${list.length ? `<table><tr><th>No.</th><th>Time</th><th>Items</th><th class="num">Total</th><th></th></tr>${list.map(o => `<tr class="${o.void ? 'off' : ''}"><td>${o.id}</td><td>${time(o.at)}</td><td>${o.lines.map(l => `${l.qty} × ${esc(l.name)}`).join(', ')}${o.void ? `<div class="tag void">Voided: ${esc(o.void.reason)}</div>` : ''}</td><td class="num">${fmt(o.t.total)}</td><td class="num"><button data-a="reprint" data-v="${o.id}">Print</button> <button data-a="view" data-v="${o.id}">View</button></td></tr>`).join('')}</table>` : '<p class="empty">No orders in this period.</p>'}</div></div>`;
  },
  menu() {
    return `<div class="page"><div class="row"><h2 class="sp">Menu</h2><button class="go" data-a="edit" data-v="">Add item</button></div><br><div class="box">${items.length ? `<table><tr><th>Item</th><th>Category</th><th class="num">Price</th><th></th></tr>${cats().flatMap(c => items.filter(i => i.cat === c)).map(i => `<tr class="${i.on ? '' : 'off'}"><td>${esc(iconOf(i))} <b>${esc(i.name)}</b>${i.on ? '' : ' (hidden)'}${i.opts.length ? `<div class="mute">${i.opts.map(o => `${esc(o.name)} +${fmt(o.price)}`).join(', ')}</div>` : ''}${addonsFor(i).length ? `<div class="mute">Add-ons: ${addonsFor(i).map(g => esc(g.name)).join(', ')}</div>` : ''}</td><td>${esc(i.cat)}</td><td class="num">${fmt(i.price)}</td><td class="num"><button data-a="up" data-v="${esc(i.id)}" aria-label="Move ${esc(i.name)} up">↑</button> <button data-a="down" data-v="${esc(i.id)}" aria-label="Move ${esc(i.name)} down">↓</button> <button data-a="edit" data-v="${esc(i.id)}">Edit</button></td></tr>`).join('')}</table>` : '<p class="empty">Your menu is empty. Add your first item.</p>'}</div></div>`;
  },
  async reports() {
    const orders = await inRange(), voids = await inRange('voids'), r = report(orders);
    const closings = (await read('closings')).sort((a, b) => b.closedAt - a.closedAt).slice(0, 30);
    const c = shift && await drawer();
    const p = (a, b) => `<tr><td>${a}</td><td class="num">${b}</td></tr>`;
    return `<div class="page"><h2>Reports</h2>${rangePicker()}<div class="two">
      <div><h3>Sales</h3><div class="box"><table>${p('Paid orders', r.count)}${p('Items sold at menu price', fmt(r.gross))}${p('Complimentary', fmt(-r.comp))}${p('Discounts', fmt(-r.disc))}${S.tax || r.tax ? p('Tax in total', fmt(r.tax)) : ''}${p('<b>Total sales</b>', `<b>${fmt(r.total)}</b>`)}${p('Paid in cash', fmt(r.cash))}${p('Paid by card', fmt(r.card))}</table></div><br><button data-a="csv">Download orders for Excel</button></div>
      <div><h3>Cash drawer</h3>${c ? `<div class="box"><table>${p('Opening cash', fmt(shift.float))}${p('Cash sales', fmt(c.sales))}${p('Cash refunds from voids', fmt(-c.refunds))}${p('Cash added or taken out', fmt(c.moves))}${p('<b>Should be in drawer</b>', `<b>${fmt(c.expected)}</b>`)}</table></div><p class="mute">Day opened ${time(shift.openedAt)}</p><div class="row"><button data-a="float">Change opening cash</button><button data-a="move">Cash in or out</button><button class="go" data-a="close">Close the day</button></div>` : '<p class="mute">The day is not open yet.</p><button class="go" data-a="openDay">Open the day</button>'}</div>
      <div><h3>Best sellers</h3><div class="box">${r.items.length ? `<table><tr><th>Item</th><th class="num">Qty</th><th class="num">Value</th></tr>${r.items.map(i => `<tr><td>${esc(i.name)}</td><td class="num">${i.qty}</td><td class="num">${fmt(i.value)}</td></tr>`).join('')}</table>` : '<p class="empty">No sales in this period.</p>'}</div><p class="mute">Value is before order discounts. Free items count in quantity only.</p></div>
      <div><h3>Voids</h3><div class="box">${voids.length ? `<table>${voids.reverse().map(v => `<tr><td>${esc(v.what)}<div class="mute">${time(v.at)} · ${esc(v.reason)}</div></td><td class="num">${fmt(v.amount)}</td></tr>`).join('')}</table>` : '<p class="empty">No voids in this period.</p>'}</div>
      <h3>Complimentary</h3><div class="box">${r.comps.length ? `<table>${r.comps.map(l => `<tr><td>${l.qty} × ${esc(l.name)}<div class="mute">Order ${l.order} · ${esc(l.comp)}</div></td><td class="num">${fmt(l.price * l.qty)}</td></tr>`).join('')}</table>` : '<p class="empty">Nothing given free in this period.</p>'}</div></div>
      </div><h3>Closed days</h3><div class="box">${closings.length ? `<table><tr><th>Closed</th><th class="num">Sales</th><th class="num">Expected cash</th><th class="num">Counted</th><th class="num">Difference</th><th></th></tr>${closings.map(z => `<tr><td>${time(z.closedAt)}</td><td class="num">${fmt(z.r.total)}</td><td class="num">${fmt(z.c.expected)}</td><td class="num">${fmt(z.counted)}</td><td class="num">${fmt(z.counted - z.c.expected)}</td><td class="num"><button data-a="printZ" data-v="${esc(z.id)}">Print</button></td></tr>`).join('')}</table>` : '<p class="empty">No closed days yet.</p>'}</div></div>`;
  },
  settings() {
    const tabs = { shop: 'Shop', screen: 'Screen', items: 'Items', cats: 'Categories', addons: 'Add-ons', quick: 'Quick buttons', backup: 'Backup' };
    return `<div class="page"><h2>Settings</h2><div class="chips sub">${Object.entries(tabs).map(([k, v]) => `<button data-a="setTab" data-v="${k}" class="${k === setTab ? 'on' : ''}">${v}</button>`).join('')}</div>${SETTINGS[setTab]()}</div>`;
  }
};

let setTab = 'shop', moving = ''; // moving: the item picked up on the Items page
const field = (n, l, h = '', x = '') => `<label>${l}${h ? `<small>${h}</small>` : ''}<input name="${n}" value="${esc(S[n] || '')}" ${x}></label>`;
const pick = (n, l, o, h = '') => `<label>${l}${h ? `<small>${h}</small>` : ''}<select name="${n}">${o.map(([v, t]) => `<option value="${v}" ${String(S[n]) === String(v) ? 'selected' : ''}>${t}</option>`).join('')}</select></label>`;
const tick = (n, l) => `<input type="hidden" name="has_${n}"><label class="chk"><input type="checkbox" name="${n}" ${S[n] ? 'checked' : ''}>${l}</label>`;
const listBox = (n, l, h, v) => `<label>${l}<small>${h}</small><textarea name="${n}" rows="5">${esc(v.join('\n'))}</textarea></label>`;
const form = body => `<form id="setForm">${body}<p class="err" role="alert"></p><button class="go">Save settings</button></form>`;
const count = (a, b) => Array.from({ length: b - a + 1 }, (_, k) => [a + k, a + k]);
const SETTINGS = {
  shop: () => form(`<div class="two"><div>
    ${field('shop', 'Shop name', '', 'required maxlength="40"')}${field('info', 'Address or phone', 'Printed at the top of the receipt')}${field('footer', 'Message at the bottom of the receipt')}${pick('paper', 'Receipt paper', [[80, '80 mm'], [58, '58 mm']])}${tick('autoPrint', 'Print the receipt automatically after payment')}</div><div>
    ${field('cur', 'Currency symbol', '', 'required maxlength="5"')}${pick('dec', 'Decimals', [[2, '3.50'], [0, '350 (no decimals)']])}${field('cur2', 'Second currency', 'Optional. Shows the total in another currency too', 'maxlength="5"')}${field('rate', 'Second currency rate', 'How much of it equals 1 of the main currency', 'inputmode="decimal"')}</div><div>
    ${field('tax', 'Tax %', 'Leave empty for no tax', 'inputmode="decimal"')}${tick('taxIn', 'Menu prices already include tax')}<br>
    ${field('pin', 'Manager PIN', 'Asked for voids, free items, discounts, Menu, Reports and Settings. Leave empty to turn off', 'type="password" inputmode="numeric" autocomplete="new-password"')}</div></div>`),
  screen: () => form(`<p class="mute">Changes how the Sell screen looks on this device.</p><div class="two"><div>
    ${pick('cols', 'Columns on tablet or computer', [[0, 'Automatic'], ...count(2, 10)], 'How many item buttons sit side by side')}${pick('colsPhone', 'Columns on a phone', count(1, 4))}${pick('size', 'Button size', [['s', 'Small'], ['m', 'Medium'], ['l', 'Large']])}</div><div>
    ${pick('side', 'Order panel', [['right', 'On the right'], ['left', 'On the left']])}${pick('theme', 'Colour', Object.entries(THEMES).map(([k, v]) => [k, v[0]]))}${tick('icons', 'Show icons on buttons')}${tick('prices', 'Show prices on buttons')}</div></div>`),
  items: () => {
    const m = items.find(i => i.id === moving);
    return `<div class="row movebar">${m ? `<b class="sp">Moving ${esc(m.name)}. Tap where it should go.</b><button data-a="edit" data-v="${esc(m.id)}">Edit</button><button data-a="pickItem" data-v="${esc(m.id)}">Cancel</button>` : '<p class="mute sp">Tap an item, then tap the place where you want it. It can go to another category too.</p><button data-a="catEdit" data-v="">Add category</button>'}</div>
    ${allCats().map(c => `<div class="row"><h3 class="sp">${esc(c.icon)} ${esc(c.name)}</h3><button class="go" data-a="addMany" data-v="${esc(c.name)}">Add items</button></div>
      <div class="grid arrange">${items.filter(i => i.cat === c.name).map(i => `<button class="item ${i.id === moving ? 'moving' : ''}" style="--c:${esc(c.color)}" data-a="pickItem" data-v="${esc(i.id)}" aria-pressed="${i.id === moving}">${S.icons && iconOf(i) ? `<i>${esc(iconOf(i))}</i>` : ''}<b>${esc(i.name)}</b><span>${i.on ? fmt(i.price) : 'Hidden'}</span></button>`).join('')}${m ? `<button class="item slot" data-a="dropEnd" data-v="${esc(c.name)}">Put it here</button>` : items.some(i => i.cat === c.name) ? '' : '<p class="mute">No items yet.</p>'}</div>`).join('') || '<p class="empty">Add a category first.</p>'}`;
  },
  cats: () => `<div class="row"><p class="mute sp">This is the order they appear on the Sell screen.</p><button class="go" data-a="catEdit" data-v="">Add category</button></div><br><div class="box">${allCats().length ? `<table>${allCats().map(c => `<tr><td><span class="dot" style="background:${esc(c.color)}">${esc(c.icon)}</span> <b>${esc(c.name)}</b></td><td class="mute">${items.filter(i => i.cat === c.name).length} items</td><td class="num"><button data-a="catUp" data-v="${esc(c.name)}" aria-label="Move ${esc(c.name)} up">↑</button> <button data-a="catDown" data-v="${esc(c.name)}" aria-label="Move ${esc(c.name)} down">↓</button> <button data-a="catEdit" data-v="${esc(c.name)}">Edit</button></td></tr>`).join('')}</table>` : '<p class="empty">No categories yet.</p>'}</div>`,
  addons: () => `<div class="row"><p class="mute sp">Make a group once, such as Milk or Syrup, and use it on many items.</p><button class="go" data-a="addonEdit" data-v="">Add a group</button></div><br><div class="box">${S.addons.length ? `<table>${S.addons.map(g => `<tr><td><b>${esc(g.name)}</b><div class="mute">${g.opts.map(o => `${esc(o.name)} +${fmt(o.price)}`).join(', ')}</div><div class="mute">For: ${esc([...g.cats, ...items.filter(i => g.items.includes(i.id)).map(i => i.name)].join(', ') || 'everything')}</div></td><td>${g.one ? 'Choose one' : 'Choose any'}${g.must ? ', required' : ''}</td><td class="num"><button data-a="addonEdit" data-v="${esc(g.id)}">Edit</button></td></tr>`).join('')}</table>` : '<p class="empty">No add-ons yet. Add your first group.</p>'}</div>`,
  quick: () => form(`<p class="mute">The buttons that save you typing. One per line.</p><div class="two">${listBox('voidWhy', 'Void reasons', 'Shown when you cancel something', S.voidWhy)}${listBox('compWhy', 'Complimentary reasons', 'Shown when you give something free', S.compWhy)}${listBox('discs', 'Discounts in %', 'Numbers only', S.discs)}${listBox('notes', 'Cash notes', 'Amounts customers often hand you', S.notes.map(plain))}</div>`),
  backup: () => `<p class="mute">Your menu, settings and sales are stored only on this device, in this browser. Download a backup often and keep it somewhere else.</p><div class="row"><button data-a="backup">Download backup</button><button data-a="restore">Restore a backup</button></div>`
};

/* ---------- reports ---------- */
let period = 'today', from = '', to = '';
const isoDay = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
function rangePicker() {
  const o = { shift: 'Since the day was opened', today: 'Today', yesterday: 'Yesterday', week: 'Last 7 days', month: 'This month', custom: 'Choose dates' };
  return `<div class="row" style="margin-bottom:14px"><select data-c="period" aria-label="Period">${Object.entries(o).map(([k, v]) => `<option value="${k}" ${k === period ? 'selected' : ''}>${v}</option>`).join('')}</select>${period === 'custom' ? `<input type="date" data-c="from" value="${from}" aria-label="From"><input type="date" data-c="to" value="${to}" aria-label="To">` : ''}</div>`;
}
function inRange(store = 'orders') {
  if (period === 'shift') return shift ? read(store, shift.id, 'shift') : Promise.resolve([]);
  const n = new Date(), day = (off = 0) => new Date(n.getFullYear(), n.getMonth(), n.getDate() + off).getTime();
  let a = day(), b = day(1);
  if (period === 'yesterday') { a = day(-1); b = day(); }
  if (period === 'week') a = day(-6);
  if (period === 'month') a = new Date(n.getFullYear(), n.getMonth(), 1).getTime();
  if (period === 'custom') {
    a = new Date(from + 'T00:00').getTime();
    const e = new Date(to + 'T00:00'); e.setDate(e.getDate() + 1); b = e.getTime();
    if (!(a < b)) return Promise.resolve([]);
  }
  return read(store, IDBKeyRange.bound(a, b, false, true), 'at');
}
const paid = (o, m) => sum(o.pay.filter(p => p.m === m), p => p.amt);
function report(all) {
  const os = all.filter(o => !o.void), by = new Map(), comps = [];
  for (const o of os) for (const l of o.lines) {
    const e = by.get(l.name) || { name: l.name, qty: 0, value: 0 };
    e.qty += l.qty; if (l.comp) comps.push({ ...l, order: o.id }); else e.value += l.price * l.qty;
    by.set(l.name, e);
  }
  const s = k => sum(os, o => o.t[k]);
  return { count: os.length, gross: s('gross'), comp: s('comp'), disc: s('disc'), tax: s('tax'), total: s('total'), cash: sum(os, o => paid(o, 'cash')), card: sum(os, o => paid(o, 'card')), comps, items: [...by.values()].sort((a, b) => b.qty - a.qty) };
}
// A void today of an order from an earlier day takes cash out of today's drawer.
async function drawer() {
  const sales = sum(await read('orders', shift.id, 'shift'), o => paid(o, 'cash'));
  const refunds = sum(await read('voids', shift.id, 'shift'), v => v.cash || 0);
  const moves = sum(shift.moves, m => m.amt);
  return { sales, refunds, moves, expected: shift.float + sales - refunds + moves };
}

/* ---------- printing ---------- */
function printOut(html) {
  $('#print').innerHTML = `<div class="rc" style="width:${S.paper === 58 ? 48 : 72}mm">${html}</div>`;
  window.print();
}
const pl = (a, b, c = '') => `<p class="${c}"><span>${esc(a)}</span><span class="num">${esc(b)}</span></p>`;
const head = () => `<p class="c b">${esc(S.shop)}</p>${S.info ? `<p class="c">${esc(S.info)}</p>` : ''}<hr>`;
function receipt(o) {
  const t = o.t;
  return `${head()}${o.void ? '<p class="c b">VOIDED</p>' : ''}${pl(o.id ? 'Order ' + o.id : 'BILL, NOT PAID', time(o.at))}${o.name ? pl(o.name, '') : ''}<hr>
    ${o.lines.map(l => pl(`${l.qty} x ${lineName(l)}`, l.comp ? 'FREE' : num(l.price * l.qty)) + (l.note ? pl('  ' + l.note, '') : '')).join('')}<hr>
    ${t.disc ? pl('Discount', '-' + num(t.disc)) : ''}${t.tax ? pl(`Tax${o.taxIn ? ' (included)' : ''}`, num(t.tax)) : ''}${pl('TOTAL', fmt(t.total), 'b')}${o.total2 ? pl('', o.total2) : ''}
    ${(o.pay || []).map(p => pl(p.m === 'cash' ? 'Cash' : 'Card', num(p.amt))).join('')}${o.change ? pl('Received', num(o.received)) + pl('Change', num(o.change)) : ''}<hr><p class="c">${esc(S.footer)}</p>`;
}
const snap = () => ({ lines: cart.lines, name: cart.name, at: Date.now(), t: totals(cart), taxIn: S.taxIn, total2: fmt2(totals(cart).total) });
const zReport = z => `${head()}<p class="c b">DAY REPORT</p>${pl('Opened', time(z.openedAt))}${pl('Closed', time(z.closedAt))}<hr>${pl('Orders', z.r.count)}${pl('Menu value', num(z.r.gross))}${pl('Complimentary', '-' + num(z.r.comp))}${pl('Discounts', '-' + num(z.r.disc))}${pl('Tax', num(z.r.tax))}${pl('Voids', `${z.voids.n} / ${num(z.voids.amount)}`)}${pl('TOTAL SALES', fmt(z.r.total), 'b')}${pl('Cash', num(z.r.cash))}${pl('Card', num(z.r.card))}<hr>${pl('Opening cash', num(z.float))}${pl('Cash sales', num(z.c.sales))}${pl('Refunds', '-' + num(z.c.refunds))}${pl('Cash in/out', num(z.c.moves))}${pl('Expected', num(z.c.expected))}${pl('Counted', num(z.counted))}${pl('Difference', num(z.counted - z.c.expected), 'b')}`;

/* ---------- actions ---------- */
const lineOf = id => cart.lines.find(l => l.id === id);
const showLine = () => $('.ln.sel')?.scrollIntoView({ block: 'nearest' });
const saveCart = () => write(s => s('kv').put(cart, 'cart'));
const changed = async () => { await saveCart(); await draw(); };
const voidRec = (what, amount, reason, cash = 0) => ({ id: uid(), at: Date.now(), shift: shift?.id || '', what, amount, reason, cash });

async function openDay() {
  const f = await ask('Open the day', '<label>Cash in the drawer now<input name="f" inputmode="decimal" value="0" autofocus></label>',
    d => { const m = money(d.get('f')); if (m === null) throw 'Enter an amount'; return { m }; }, 'Open the day');
  if (!f) return false;
  const next = { id: uid(), openedAt: Date.now(), float: f.m, moves: [] };
  await write(s => s('kv').put(next, 'shift'));
  shift = next;
  return true;
}
// The first sale opens the day by itself, starting from the cash counted at the last close.
async function autoOpen() {
  const last = (await read('closings')).sort((a, b) => b.closedAt - a.closedAt)[0];
  const next = { id: uid(), openedAt: Date.now(), float: last ? last.counted : 0, moves: [] };
  await write(s => s('kv').put(next, 'shift'));
  shift = next;
}
// Takes qty off a line. A line already saved to an open order is recorded as a void.
async function removeLine(l, qty) {
  let v = null;
  if (l.saved) {
    if (!(await manager())) return;
    const r = await ask(`Void ${l.name}`, (qty ? '' : qtyField(l.qty)) + reasonField(S.voidWhy), d => ({ reason: reasonOf(d), qty: qty || qtyOf(d, l.qty) }), 'Void');
    if (!r) return;
    qty = r.qty;
    v = voidRec(`${qty} × ${lineName(l)}${cart.name ? ` (${cart.name})` : ''}`, l.price * qty, r.reason);
  }
  l.qty -= qty || l.qty;
  cart.lines = cart.lines.filter(x => x.qty > 0);
  await storeEdit(v ? [v] : []);
  await draw();
}
// Saves the current order, its open-order copy and any void records together.
async function storeEdit(voids = []) {
  const had = tickets.find(t => t.id === cart.id);
  if (had && voids.length) {
    if (cart.lines.length) tickets = tickets.map(t => (t.id === cart.id ? structuredClone(cart) : t));
    else { tickets = tickets.filter(t => t.id !== cart.id); cart = blank(); }
    // everything now in the stored copy counts as saved
    cart.lines.forEach(l => { l.saved = true; });
    tickets.forEach(t => t.lines.forEach(l => { l.saved = true; }));
  }
  await write(s => { voids.forEach(v => s('voids').put(v)); s('kv').put(tickets, 'tickets'); s('kv').put(cart, 'cart'); });
}

async function saveSet(change, nextItems = items) {
  const next = { ...S, ...change };
  await write(s => { s('kv').put(next, 'settings'); s('kv').put(nextItems, 'items'); });
  S = next; items = nextItems;
  await draw();
}
function moveCat(name, by) {
  const l = allCats(), a = l.findIndex(c => c.name === name), b = a + by;
  if (!l[b]) return;
  [l[a], l[b]] = [l[b], l[a]];
  return saveSet({ cats: l });
}
function moveItem(id, by) { // swaps with the next item of the same category
  const l = [...items], a = l.findIndex(i => i.id === id);
  let b = a + by;
  while (l[b] && l[b].cat !== l[a].cat) b += by;
  if (!l[b]) return;
  [l[a], l[b]] = [l[b], l[a]];
  return saveSet({}, l);
}

const A = {
  async tab(v) {
    if (v === tab) return;
    if (['menu', 'reports', 'settings'].includes(v) && !['menu', 'reports', 'settings'].includes(tab) && !(await manager())) return;
    tab = v; moving = ''; await draw(); $('#main').scrollTop = 0;
  },
  cat(v) { cat = v; return draw().then(() => { const g = $('.left .grid, .addons'); if (g) g.scrollTop = 0; }); },
  cartUp() { cartUp = !cartUp; return draw(); },
  async add(id) {
    const i = items.find(x => x.id === id);
    const groups = groupsOf(i);
    // A required group starts on its first choice, so one tap is always enough.
    const picks = groups.filter(g => g.must).map(g => ({ g: g.id, ...g.opts[0] }));
    // Items with add-ons get a line per tap, so "Large" changes one drink and not all of them.
    const same = !groups.length && cart.lines.find(l => !l.saved && !l.comp && !l.note && !l.opts.length && l.item === id && l.price === i.price && l.name === i.name);
    if (same) { same.qty++; sel = same.id; }
    else {
      const l = { id: uid(), item: id, name: i.name, opts: picks.map(p => p.name), picks, price: i.price + sum(picks, p => p.price), qty: 1, note: '', comp: '', saved: false };
      cart.lines.push(l); sel = l.id;
    }
    cleared = lastPaid = null;
    await changed(); showLine();
  },
  async opt(v) {
    const [id, gid, k] = v.split('|'), l = lineOf(id), g = lineGroups(l).find(x => x.id === gid), o = g?.opts[k];
    if (!o) return;
    const old = picksOf(l), mine = old.filter(p => p.g === gid), had = mine.some(p => p.name === o.name);
    if (had && g.must && mine.length === 1) return toast(`${g.name} needs one choice`);
    const picks = had ? old.filter(p => !(p.g === gid && p.name === o.name)) : [...old.filter(p => !(g.one && p.g === gid)), { g: gid, ...o }];
    l.price += sum(picks, p => p.price) - sum(old, p => p.price);
    l.picks = picks; l.opts = picks.map(p => p.name);
    await changed(); showLine();
  },
  async sel(id) { sel = id; cat = ADDONS; cartUp = false; await draw(); showLine(); },
  async undo() { if (cleared && !cart.lines.length) { cart = cleared; cleared = null; await changed(); } },
  async more(id) {
    const l = lineOf(id);
    if (!l.saved) l.qty++;
    else {
      const twin = cart.lines.find(x => x.from === id && !x.saved && !x.comp);
      if (twin) twin.qty++; else cart.lines.push({ ...l, id: uid(), from: id, qty: 1, saved: false });
    }
    await changed();
  },
  less(id) { return removeLine(lineOf(id), 1); },
  void(id) { return removeLine(lineOf(id)); },
  async note(id) {
    const l = lineOf(id), r = await ask('Note', `<label>Note for ${esc(l.name)}<input name="n" maxlength="80" value="${esc(l.note)}" autocomplete="off" autofocus></label>`, d => ({ n: d.get('n').trim() }), 'Save');
    if (r) { l.note = r.n; await changed(); }
  },
  async comp(id) {
    const l = lineOf(id);
    if (l.comp) { l.comp = ''; return changed(); }
    if (!(await manager())) return;
    const r = await ask(`Give ${l.name} free`, qtyField(l.qty) + reasonField(S.compWhy), d => ({ reason: reasonOf(d), qty: qtyOf(d, l.qty) }), 'Make it free');
    if (!r) return;
    if (r.qty < l.qty) { l.qty -= r.qty; cart.lines.splice(cart.lines.indexOf(l) + 1, 0, { ...l, id: uid(), qty: r.qty, comp: r.reason }); }
    else l.comp = r.reason;
    await changed();
  },
  async compAll() {
    if (!(await manager())) return;
    const r = await ask('Give the whole order free', reasonField(S.compWhy), d => ({ reason: reasonOf(d) }), 'Make it free');
    if (r) { cart.lines.forEach(l => { l.comp = l.comp || r.reason; }); await changed(); }
  },
  async disc() {
    if (!(await manager())) return;
    const d0 = cart.disc;
    const r = await ask('Discount', `<div class="chips">${S.discs.map(p => `<button type="button" data-to="v" data-fill="${p}%">${p}%</button>`).join('')}</div><label>Discount<small>Type 10% or an amount such as 1.50. Empty removes it</small><input name="v" autocomplete="off" value="${d0 ? (d0.pct ? d0.pct + '%' : plain(d0.amt)) : ''}"></label>`, d => {
      const v = d.get('v').trim();
      if (!v) return { x: null };
      if (v.endsWith('%')) { const p = Number(v.slice(0, -1).replace(',', '.')); if (!(p > 0 && p <= 100)) throw 'Enter a percentage from 1 to 100'; return { x: { pct: p } }; }
      const m = money(v); if (m === null) throw 'Enter an amount or a percentage'; return { x: m ? { amt: m } : null };
    }, 'Apply');
    if (r) { cart.disc = r.x; await changed(); }
  },
  async clear() {
    const saved = cart.lines.filter(l => l.saved);
    if (saved.length) {
      if (!(await manager())) return;
      const r = await ask('Void this open order', reasonField(S.voidWhy), d => ({ reason: reasonOf(d) }), 'Void order');
      if (!r) return;
      const v = saved.map(l => voidRec(`${l.qty} × ${lineName(l)} (${cart.name})`, l.price * l.qty, r.reason));
      cart.lines = [];
      await storeEdit(v);
      return draw();
    }
    cleared = cart; cart = blank(); if (cat === ADDONS) cat = '';
    await changed();
  },
  async hold() {
    const r = await ask('Save as open order', `<label>Customer name or table<input name="n" maxlength="40" value="${esc(cart.name)}" autocomplete="off" autofocus></label>`, d => { const n = d.get('n').trim(); if (!n) throw 'Enter a name or table'; return { n }; }, 'Save');
    if (!r) return;
    const t = { ...cart, name: r.n, at: cart.at || Date.now(), lines: cart.lines.map(l => ({ ...l, saved: true })) };
    const next = tickets.some(x => x.id === t.id) ? tickets.map(x => (x.id === t.id ? t : x)) : [...tickets, t], empty = blank();
    await write(s => { s('kv').put(next, 'tickets'); s('kv').put(empty, 'cart'); });
    tickets = next; cart = empty; cartUp = false; cleared = null; if (cat === ADDONS) cat = '';
    await draw(); toast('Saved to open orders');
  },
  async resume(id) {
    if (cart.id !== id) {
      const old = tickets.find(t => t.id === cart.id);
      const unsaved = cart.lines.length && (!old || JSON.stringify(old) !== JSON.stringify(cart));
      if (unsaved) return toast('Finish, save or clear the order in Sell first');
      cart = structuredClone(tickets.find(t => t.id === id));
      cleared = lastPaid = null; await saveCart();
    }
    tab = 'sell'; cartUp = true; await draw();
  },
  async bill() {
    if (cart.lines.length) return printOut(receipt(snap()));
    const n = await getKv('lastNo');
    return n ? A.reprint(n) : toast('No receipt to print yet');
  },
  async reprint(n) { const [o] = await read('orders', +n); if (o) printOut(receipt(o)); },
  async pay() {
    if (!shift) await autoOpen();
    const due = totals(cart).total;
    let r = { pay: [], received: 0, change: 0 };
    if (due > 0) {
      const notes = [...new Set(S.notes)].filter(n => n > due).sort((a, b) => a - b).slice(0, 5);
      r = await ask('Payment', `<p class="due">${fmt(due)}</p>${fmt2(due) ? `<p class="mute">${esc(fmt2(due))}</p>` : ''}
        <label>How much did they give you?<input name="c" class="cash" inputmode="decimal" autocomplete="off" placeholder="${plain(due)}" autofocus></label>
        <div class="chips"><button type="button" data-note="${plain(due)}">Exact</button>${notes.map(n => `<button type="button" data-note="${plain(n)}">${fmt(n)}</button>`).join('')}</div>
        <button type="button" id="card" style="width:100%">Card</button><p id="ch" aria-live="polite"></p>`,
      (d, f) => {
        const card = f.dataset.card, text = d.get('c').trim(), c = text ? money(text) : null;
        delete f.dataset.card;
        if (text && c === null) throw 'Enter an amount such as 10';
        if (card) return c > 0 && c < due ? { pay: [{ m: 'cash', amt: c }, { m: 'card', amt: due - c }], received: c, change: 0 } : { pay: [{ m: 'card', amt: due }], received: 0, change: 0 };
        const got = text ? c : due;
        if (got < due) throw `Still missing ${fmt(due - got)}`;
        return { pay: [{ m: 'cash', amt: due }], received: got, change: got - due };
      }, 'Paid', f => {
        const opened = Date.now(), i = f.elements.c;
        // A double tap on Pay must not land on one of these buttons and finish the sale.
        const tap = fn => () => { if (Date.now() - opened > 350) { fn(); f.requestSubmit(); } };
        f.querySelectorAll('[data-note]').forEach(b => { b.onclick = tap(() => { i.value = b.dataset.note; }); });
        f.querySelector('#card').onclick = tap(() => { f.dataset.card = 1; });
        i.addEventListener('input', () => {
          const c = money(i.value);
          f.querySelector('#ch').textContent = c > due ? `Change ${fmt(c - due)}` : '';
          f.querySelector('#card').textContent = c > 0 && c < due ? `Rest by card ${fmt(due - c)}` : 'Card';
        });
      });
    }
    if (!r) return;
    const o = { ...snap(), shift: shift.id, disc: cart.disc, ...r, void: null };
    const n = ((await getKv('lastNo')) || 0) + 1, left = tickets.filter(x => x.id !== cart.id), empty = blank();
    o.id = n;
    await write(s => { s('orders').add(o); s('kv').put(n, 'lastNo'); s('kv').put(left, 'tickets'); s('kv').put(empty, 'cart'); });
    tickets = left; cart = empty; cartUp = false; cleared = null; if (cat === ADDONS) cat = ''; lastPaid = o;
    await draw();
    if (o.change) toast(`Order ${n} paid. Change ${fmt(o.change)}`, 7000);
    if (S.autoPrint) { await new Promise(ok => setTimeout(ok, 60)); printOut(receipt(o)); } // lets the change appear first
  },
  async view(v) {
    const [o] = await read('orders', +v);
    let act = '';
    await ask(`Order ${o.id}`, `<div class="rc">${receipt(o)}</div>${o.void ? `<p class="tag void">Voided ${time(o.void.at)}: ${esc(o.void.reason)}</p>` : '<br><button type="button" class="bad" id="vo" style="width:100%">Void this order</button>'}`, () => { act = 'print'; return true; }, 'Print', f => {
      const b = f.querySelector('#vo'); if (b) b.onclick = () => { act = 'void'; $('#dlg').close(); };
      f.querySelector('.x').textContent = 'Close';
    });
    if (act === 'print') printOut(receipt(o));
    if (act === 'void') {
      if (!(await manager())) return;
      if (!shift) await autoOpen();
      const cash = paid(o, 'cash'), card = paid(o, 'card');
      const give = [cash && `${fmt(cash)} in cash`, card && `${fmt(card)} on the card machine`].filter(Boolean).join(' and ');
      const r = await ask(`Void order ${o.id}`, `<p>${give ? `Give back ${give}.` : 'This order was free.'} The order stays in the list, marked as voided.</p>${reasonField(S.voidWhy)}`, d => ({ reason: reasonOf(d) }), 'Void order');
      if (!r) return;
      o.void = { at: Date.now(), reason: r.reason };
      await write(s => { s('orders').put(o); s('voids').put(voidRec(`Order ${o.id}`, o.t.total, r.reason, cash)); });
      await draw(); toast(`Order ${o.id} voided`);
    }
  },
  async edit(id) {
    const i = items.find(x => x.id === id) || { id: uid(), name: '', cat: (cat !== ADDONS && cat) || cats()[0] || '', price: null, on: true, opts: [] };
    let del = false;
    const r = await ask(id ? 'Edit item' : 'Add item', `<label>Name<input name="name" value="${esc(i.name)}" maxlength="40" autocomplete="off" ${id ? '' : 'autofocus'}></label>
      <label>Price<input name="price" inputmode="decimal" autocomplete="off" value="${i.price === null ? '' : plain(i.price)}"></label>
      <label>Category<small>Pick one or type a new one</small><input name="cat" list="cl0" maxlength="30" autocomplete="off" value="${esc(i.cat)}"><datalist id="cl0">${allCats().map(c => `<option value="${esc(c.name)}">`).join('')}</datalist></label>
      <label>Sizes and extras<small>Only for this item. One per line with the added price, e.g. Large 1.00. For shared ones use Settings, Add-ons</small><textarea name="opts" rows="3">${optsText(i.opts)}</textarea></label>${iconField(i.icon)}
      <label class="chk"><input type="checkbox" name="on" ${i.on ? 'checked' : ''}>Show on the Sell screen</label>${id ? '<button type="button" class="bad" id="del">Delete item</button>' : ''}`, d => {
      const name = d.get('name').trim(), c = d.get('cat').trim(), price = money(d.get('price'));
      if (!name) throw 'Enter a name'; if (price === null) throw 'Enter a price'; if (!c) throw 'Enter a category';
      const opts = parseOpts(d.get('opts'));
      return { id: i.id, name, cat: c, price, opts, icon: d.get('icon').trim(), on: !!d.get('on') };
    }, 'Save', f => { const b = f.querySelector('#del'); if (b) b.onclick = () => { del = true; $('#dlg').close(); }; });
    let next;
    if (del) { if (!(await confirmBox(`Delete ${i.name}?`, 'Past orders keep it. To hide it for a while, edit it and turn off "Show on the Sell screen".', 'Delete'))) return; next = items.filter(x => x.id !== id); }
    else if (r) next = id ? items.map(x => (x.id === id ? r : x)) : [...items, r];
    else return;
    moving = '';
    await write(s => s('kv').put(next, 'items'));
    items = next; await draw();
  },
  up(id) { return moveItem(id, -1); },
  down(id) { return moveItem(id, 1); },
  setTab(v) { setTab = v; moving = ''; return draw(); },
  async pickItem(id) {
    const m = items.find(i => i.id === moving);
    if (!m || m.id === id) { moving = m ? '' : id; return draw(); }
    const target = items.find(i => i.id === id);
    // Moving forward lands after the tapped item, moving back lands before it: it takes that place.
    const after = m.cat === target.cat && items.indexOf(m) < items.indexOf(target);
    const l = items.filter(i => i !== m);
    l.splice(l.indexOf(target) + (after ? 1 : 0), 0, { ...m, cat: target.cat });
    moving = '';
    await saveSet({}, l);
  },
  async dropEnd(c) {
    const m = items.find(i => i.id === moving);
    if (!m) return;
    moving = '';
    await saveSet({}, [...items.filter(i => i !== m), { ...m, cat: c }]);
  },
  async addMany(c) {
    if (tab === 'sell' && !(await manager())) return;
    const r = await ask('Add items', `<label>Category<select name="cat">${catNames().map(n => `<option ${n === c ? 'selected' : ''}>${esc(n)}</option>`).join('')}</select></label>
      <label>Items<small>One per line: the name, then the price</small><textarea name="list" rows="8" placeholder="Mocha 4.00&#10;Flat white 3.50&#10;Hot chocolate 3.75" autofocus></textarea></label>`, d => {
      const to = d.get('cat'), lines = d.get('list').split('\n').map(x => x.trim()).filter(Boolean);
      if (!lines.length) throw 'Write at least one item';
      const have = new Set(items.filter(i => i.cat === to).map(i => i.name.toLowerCase()));
      return lines.map(x => {
        const m = x.match(/^(.+?)[\s,:=\-–]+([\d.,]+)$/), price = m && money(m[2]), name = m && m[1];
        if (price == null) throw `Add a price after "${x}"`;
        if (name.length > 40) throw `This name is too long: "${name}"`;
        if (have.has(name.toLowerCase())) throw `"${name}" is already in ${to}`;
        have.add(name.toLowerCase());
        return { id: uid(), name, cat: to, price, on: true, opts: [], icon: '' };
      });
    }, 'Add all');
    if (!r) return;
    if (tab === 'sell') cat = r[0].cat;
    await saveSet({}, [...items, ...r]);
    toast(r.length === 1 ? '1 item added' : `${r.length} items added`);
  },
  catUp(n) { return moveCat(n, -1); },
  catDown(n) { return moveCat(n, 1); },
  async catEdit(name) {
    const list = allCats(), c = list.find(x => x.name === name) || { name: '', icon: '', color: COLORS[list.length % COLORS.length] };
    const used = items.some(i => i.cat === name);
    let del = false;
    const r = await ask(name ? 'Edit category' : 'Add category', `<label>Name<input name="name" maxlength="30" autocomplete="off" value="${esc(c.name)}"></label>
      <fieldset><legend>Colour</legend><div class="chips">${COLORS.map(x => `<label class="sw" style="background:${x}"><input type="radio" name="color" value="${x}" aria-label="Colour ${COLORS.indexOf(x) + 1}" ${x === c.color ? 'checked' : ''}></label>`).join('')}</div></fieldset>${iconField(c.icon)}
      ${name && !used ? '<button type="button" class="bad" id="del">Delete category</button>' : ''}`, d => {
      const n = d.get('name').trim();
      if (!n) throw 'Enter a name';
      if (n !== name && list.some(x => x.name === n)) throw 'You already have a category with this name';
      return { name: n, color: d.get('color') || c.color, icon: d.get('icon').trim() };
    }, 'Save', f => { const b = f.querySelector('#del'); if (b) b.onclick = () => { del = true; $('#dlg').close(); }; });
    if (!r && !del) return;
    const next = del ? list.filter(x => x.name !== name) : name ? list.map(x => (x.name === name ? r : x)) : [...list, r];
    const addons = S.addons.map(g => ({ ...g, cats: g.cats.map(x => (x === name && r ? r.name : x)) }));
    await saveSet({ cats: next, addons }, r && name ? items.map(i => (i.cat === name ? { ...i, cat: r.name } : i)) : items);
  },
  async addonEdit(id) {
    const g = S.addons.find(x => x.id === id) || { id: uid(), name: '', opts: [], one: false, must: false, cats: [], items: [] };
    let del = false;
    const r = await ask(id ? 'Edit add-on group' : 'Add an add-on group', `<label>Group name<small>For example Milk, Syrup or Extra shots</small><input name="name" maxlength="40" autocomplete="off" value="${esc(g.name)}"></label>
      <label>Choices<small>One per line with the added price, e.g. Oat milk 0.75. No price means free</small><textarea name="opts" rows="4">${optsText(g.opts)}</textarea></label>
      <label>The customer can<select name="one"><option value="">Choose any number</option><option value="1" ${g.one ? 'selected' : ''}>Choose only one</option></select></label>
      <label class="chk"><input type="checkbox" name="must" ${g.must ? 'checked' : ''}>Always needs a choice (starts on the first one)</label>
      <fieldset><legend>Use it on</legend><p class="mute">Tick nothing to use it on everything.</p>${catNames().map(c => `<label class="chk"><input type="checkbox" name="cats" value="${esc(c)}" ${g.cats.includes(c) ? 'checked' : ''}>Everything in ${esc(c)}</label><details ${items.some(i => i.cat === c && g.items.includes(i.id)) ? 'open' : ''}><summary>Or only some ${esc(c)}</summary>${items.filter(i => i.cat === c).map(i => `<label class="chk"><input type="checkbox" name="items" value="${esc(i.id)}" ${g.items.includes(i.id) ? 'checked' : ''}>${esc(i.name)}</label>`).join('')}</details>`).join('')}</fieldset>
      ${id ? '<button type="button" class="bad" id="del">Delete group</button>' : ''}`, d => {
      const name = d.get('name').trim(), opts = parseOpts(d.get('opts'));
      if (!name) throw 'Enter a group name';
      if (!opts.length) throw 'Enter at least one choice';
      return { id: g.id, name, opts, one: !!d.get('one'), must: !!d.get('must'), cats: d.getAll('cats'), items: d.getAll('items') };
    }, 'Save', f => { const b = f.querySelector('#del'); if (b) b.onclick = () => { del = true; $('#dlg').close(); }; });
    if (del) { if (await confirmBox(`Delete ${g.name}?`, 'Past orders keep it.', 'Delete')) await saveSet({ addons: S.addons.filter(x => x.id !== id) }); return; }
    if (r) await saveSet({ addons: id ? S.addons.map(x => (x.id === id ? r : x)) : [...S.addons, r] });
  },
  async openDay() { if (await openDay()) await draw(); },
  async float() {
    const r = await ask('Opening cash', `<label>Cash in the drawer when the day started<input name="f" inputmode="decimal" autocomplete="off" value="${plain(shift.float)}" autofocus></label>`, d => { const m = money(d.get('f')); if (m === null) throw 'Enter an amount'; return { m }; }, 'Save');
    if (!r) return;
    const next = { ...shift, float: r.m };
    await write(s => s('kv').put(next, 'shift'));
    shift = next; await draw();
  },
  async move() {
    const r = await ask('Cash in or out', '<div class="seg"><label><input type="radio" name="d" value="-1" checked>Take out</label><label><input type="radio" name="d" value="1">Put in</label></div><label>Amount<input name="a" inputmode="decimal" autocomplete="off"></label>' + reasonField(['Milk', 'Supplies', 'Change', 'Owner']), d => { const m = money(d.get('a')); if (!m) throw 'Enter an amount'; return { at: Date.now(), amt: m * +d.get('d'), reason: reasonOf(d) }; }, 'Save');
    if (!r) return;
    const next = { ...shift, moves: [...shift.moves, r] };
    await write(s => s('kv').put(next, 'shift'));
    shift = next; await draw();
  },
  async close() {
    if (tickets.length && !(await confirmBox('Open orders remain', `${tickets.length} open order(s) are not paid. They will carry over to the next day.`, 'Continue'))) return;
    const c = await drawer(), r = await ask('Close the day', `<p>There should be <b>${fmt(c.expected)}</b> in the drawer.</p><label>Cash you counted<input name="n" inputmode="decimal" autocomplete="off" autofocus></label>`, d => { const m = money(d.get('n')); if (m === null) throw 'Count the cash and enter the amount'; return { m }; }, 'Close the day');
    if (!r) return;
    const vs = await read('voids', shift.id, 'shift');
    const { comps, items: sold, ...rep } = report(await read('orders', shift.id, 'shift'));
    const z = { ...shift, closedAt: Date.now(), c, counted: r.m, r: rep, sold, voids: { n: vs.length, amount: sum(vs, v => v.amount) } };
    await write(s => { s('closings').put(z); s('kv').delete('shift'); });
    shift = null; await draw();
    if (await ask('Day closed', `<p>Difference: <b>${fmt(z.counted - c.expected)}</b></p><p class="mute">This is a good moment to download a backup from Settings.</p>`, () => true, 'Print report', f => { f.querySelector('.x').textContent = 'Done'; })) printOut(zReport(z));
  },
  async printZ(id) { printOut(zReport((await read('closings', id))[0])); },
  async csv() {
    const os = await inRange();
    const q = v => { v = String(v ?? ''); if (/^[=+\-@]/.test(v) && isNaN(v)) v = "'" + v; return `"${v.replace(/"/g, '""')}"`; };
    const rows = [['Order', 'Date', 'Name', 'Items', 'Menu value', 'Complimentary', 'Discount', 'Tax', 'Total', 'Cash', 'Card', 'Voided', 'Void reason'],
      ...os.map(o => [o.id, new Date(o.at).toLocaleString('sv'), o.name, o.lines.map(l => `${l.qty} x ${lineName(l)}${l.comp ? ' (free)' : ''}`).join('; '), ...[o.t.gross, o.t.comp, o.t.disc, o.t.tax, o.t.total, paid(o, 'cash'), paid(o, 'card')].map(plain), o.void ? 'yes' : '', o.void?.reason])];
    save('\ufeff' + rows.map(r => r.map(q).join(',')).join('\r\n'), `orders-${isoDay(new Date())}.csv`, 'text/csv');
  },
  async backup() {
    const [orders, voids, closings, lastNo] = await Promise.all([read('orders'), read('voids'), read('closings'), getKv('lastNo')]);
    save(JSON.stringify({ app: 'coffee-pos', v: 1, at: Date.now(), kv: { settings: S, items, tickets, shift, cart, lastNo: lastNo || 0 }, orders, voids, closings }), `pos-backup-${isoDay(new Date())}.json`, 'application/json');
  },
  restore() {
    const i = document.createElement('input'); i.type = 'file'; i.accept = '.json,application/json';
    i.onchange = guard(async () => {
      let b;
      try { b = JSON.parse(await i.files[0].text()); } catch { b = null; }
      if (b?.app !== 'coffee-pos' || !b.kv?.settings || ![b.kv.items, b.kv.tickets, b.orders, b.voids, b.closings].every(Array.isArray)) return toast('This is not a backup from this POS');
      if (!(await confirmBox('Restore this backup?', `Backup from ${time(b.at)} with ${b.orders.length} orders. It replaces everything on this device now.`, 'Replace everything'))) return;
      await write(s => {
        STORES.forEach(n => s(n).clear());
        for (const [k, v] of Object.entries(b.kv)) if (v != null) s('kv').put(v, k);
        for (const n of ['orders', 'voids', 'closings']) b[n].forEach(x => s(n).put(x));
      });
      location.reload();
    });
    i.click();
  }
};
function save(text, name, type) {
  const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([text], { type })); a.download = name; a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 10000);
}

/* ---------- events ---------- */
// One action at a time, so a double tap cannot record a sale twice.
let busy = false;
const guard = fn => async (...a) => {
  if (busy) return;
  busy = true;
  try { await fn(...a); } catch (e) { console.error(e); toast('Not saved: ' + (e.message || e)); } finally { busy = false; }
};
const act = guard((a, v) => A[a](v));
// Quick taps while the last one is still saving wait their turn instead of being lost.
const run = (a, v) => (busy && ['add', 'opt', 'more'].includes(a) && !$('#dlg').open ? setTimeout(run, 10, a, v) : act(a, v));
document.addEventListener('click', e => { const b = e.target.closest('[data-a]'); if (b) run(b.dataset.a, b.dataset.v); });
document.addEventListener('change', guard(async e => {
  const c = e.target.dataset?.c; if (!c) return;
  if (c === 'period') { period = e.target.value; if (period === 'custom' && !from) from = to = isoDay(new Date()); }
  if (c === 'from') from = e.target.value;
  if (c === 'to') to = e.target.value;
  await draw();
}));
document.addEventListener('submit', e => { if (e.target.id === 'setForm') { e.preventDefault(); saveSettings(e); } });
const saveSettings = guard(async e => {
  // Each settings page sends only its own fields; the rest stay as they are.
  const d = new FormData(e.target), next = { ...S }, err = m => { e.target.querySelector('.err').textContent = m; };
  const lines = v => [...new Set(v.split('\n').map(x => x.trim()).filter(Boolean))];
  for (const [k, raw] of d) {
    const v = raw.trim();
    if (k.startsWith('has_')) next[k.slice(4)] = d.has(k.slice(4));
    else if (k in next && typeof DEFAULTS[k] === 'boolean') continue;
    else if (typeof DEFAULTS[k] === 'number') next[k] = Number(v.replace(',', '.') || 0);
    else if (k === 'voidWhy' || k === 'compWhy') next[k] = lines(v);
    else if (k === 'discs') next[k] = lines(v).map(x => Number(x.replace('%', '').replace(',', '.')));
    else if (k === 'notes') next[k] = lines(v).map(money);
    else next[k] = v;
  }
  if (!next.shop || !next.cur) return err('Shop name and currency are required');
  if (!(next.tax >= 0 && next.tax <= 100)) return err('Tax must be from 0 to 100');
  if (!(next.rate >= 0)) return err('The second currency rate must be a number');
  if (next.discs.some(x => !(x > 0 && x <= 100))) return err('Discounts must be numbers from 1 to 100');
  if (next.notes.some(x => !x)) return err('Cash notes must be amounts such as 20');
  await saveSet(next);
  toast('Settings saved');
});

async function start() {
  db = await openDb();
  S = { ...DEFAULTS, ...(await getKv('settings')) };
  items = await getKv('items');
  if (!items) { items = SAMPLE; await write(s => s('kv').put(items, 'items')); }
  tickets = (await getKv('tickets')) || [];
  shift = (await getKv('shift')) || null;
  cart = (await getKv('cart')) || blank();
  await draw();
  navigator.storage?.persist?.();
  if ('serviceWorker' in navigator && location.protocol !== 'file:') navigator.serviceWorker.register('sw.js').catch(console.error);
}
const fail = e => { console.error(e); $('#main').innerHTML = '<p class="empty">The POS could not open its storage. Private browsing can cause this. Open it in a normal window.</p>'; };
// Two open copies would overwrite each other's orders, so only one may run.
if (navigator.locks) navigator.locks.request('coffee-pos', { ifAvailable: true }, async lock => {
  if (!lock) { $('nav').hidden = true; $('#main').innerHTML = '<p class="empty">The POS is already open in another tab or window. Use that one, or close it and reload this page.</p>'; return; }
  await start().catch(fail);
  return new Promise(() => {});
}); else start().catch(fail);
