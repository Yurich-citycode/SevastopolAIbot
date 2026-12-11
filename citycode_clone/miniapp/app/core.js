/* CITY CODE 2.0 — ядро Mini App.
   Один файл на всё приложение: данные, доступ, навигация, экраны.
   Пока данные демонстрационные. Когда подключим backend (этап C) —
   меняется только объект api, ни один экран не трогаем. */

'use strict';

/* ═══════════════════════ 1. ДЕМО-ДАННЫЕ ═══════════════════════
   Форма совпадает с ответами backend: rank / membership / role
   приходят с сервера, фронт их только показывает. */

const DEMO = {
  me: {
    name: 'Вероника Д.',
    passportId: 'CC-069921',
    since: '2024',
    rank: 'Исследователь',
    xp: 1240,
    nextRank: { name: 'Проводник', need: 2000 },
    membership: 'founders',        // none | basic | founders
    membershipUntil: '14 марта 2027',
    role: 'ambassador',            // resident | ambassador | partner | admin
  },
  wallet: {
    xp: 1240,
    points: 830,
    earnings: { accrued: 4200, pending: 850, paid: 2100 },
  },
  partners: [
    { id: 'PT-a91f', name: 'Кофейня «Арка»', cat: 'Кофе', dist: 420,
      budget: 10, reward: 'Баллы после покупки', perks: 'Скидка 10% по паспорту',
      initial: 'А', hue: 22, story: 'Обжаривают зерно на месте, стойка у окна смотрит на бухту.' },
    { id: 'PT-b22c', name: 'Ресторан «Бухта»', cat: 'Рестораны', dist: 890,
      budget: 12, reward: 'Купон на следующую покупку', perks: 'Столик вне очереди',
      initial: 'Б', hue: 34, story: 'Рыба с утреннего рынка, вид на рейд.' },
    { id: 'PT-c14e', name: 'Пекарня «Соль»', cat: 'Пекарни', dist: 1150,
      budget: 8, reward: 'Подарок', perks: 'Дегустация при визите',
      initial: 'С', hue: 16, story: 'Хлеб на закваске, окна во двор.' },
    { id: 'PT-d77a', name: 'Винодельня «Ласпи»', cat: 'Гастрономия', dist: 12400,
      budget: 15, reward: 'Баллы после покупки', perks: 'Дегустация для Founders',
      initial: 'Л', hue: 356, story: 'Терруар ЮБК, маленькие партии.' },
    { id: 'PT-e33b', name: 'Сёрф-клуб «Волна»', cat: 'Активности', dist: 3200,
      budget: 10, reward: 'Скидка до оплаты', perks: 'Прокат со скидкой',
      initial: 'В', hue: 198, story: 'Выходят в море от Яшмового пляжа.' },
    { id: 'PT-f18d', name: 'Книжный «Порт»', cat: 'Культура', dist: 730,
      budget: 9, reward: 'Купон на следующую покупку', perks: 'Закрытые чтения',
      initial: 'П', hue: 265, story: 'Малый зал, лекции по средам.' },
  ],
  events: [
    { t: '19:30', title: 'Арка · дегустация', sub: 'Кофейня «Арка»', amount: '+250 ₽', kind: 'accrual' },
    { t: '14:02', title: 'Приглашён клиент', sub: 'по ссылке ccdb08fd', amount: '', kind: 'invite' },
    { t: '12:15', title: '«Бухта» · ужин', sub: 'чек 3 200 ₽', amount: '+192 ₽', kind: 'accrual' },
    { t: 'вчера', title: 'Визит подтверждён', sub: 'Пекарня «Соль»', amount: '+38', kind: 'points' },
    { t: 'вчера', title: 'Выплата', sub: 'на карту · 2 100 ₽', amount: '−2 100 ₽', kind: 'payout' },
    { t: '09 дек', title: 'Достигнут ранг', sub: 'Исследователь · 800 XP', amount: '', kind: 'rank' },
  ],
  perks: [
    { title: 'Скидка 10%', where: 'Кофейня «Арка»', tag: 'по паспорту', ok: true },
    { title: 'Столик вне очереди', where: 'Ресторан «Бухта»', tag: 'по паспорту', ok: true },
    { title: 'Дегустация', where: 'Винодельня «Ласпи»', tag: 'Founders', ok: true },
    { title: 'Закрытые чтения', where: 'Книжный «Порт»', tag: 'по паспорту', ok: true },
    { title: 'Гостевой пропуск +1', where: 'CITY CODE', tag: 'Founders', ok: false },
  ],
  growth: {
    code: 'ccdb08fd',
    link: 'https://t.me/SevastopolAIBot?start=ccdb08fd',
    invited: 24,
    buyers: 11,
    turnover: 38450,
    accrued: 4200,
    paid: 2100,
  },
};

/* ═══════════════════════ 2. ДОСТУП ═══════════════════════
   Та же логика, что в citycode_access.py: три независимые оси.
   Здесь она нужна ТОЛЬКО для демонстрации «раздел виден, но закрыт».
   Настоящая проверка — на сервере, фронт решения не принимает. */

const ACCESS = {
  RANKS: ['Гость', 'Житель', 'Исследователь', 'Проводник', 'Амбассадор', 'Легенда'],
  RULES: {
    passport: {},
    partners: {},
    perks: {},
    'perks.founders': { membership: 'founders' },
    wallet: {},
    'wallet.rewards': { minRank: 'Житель' },
    'wallet.earnings': { role: 'ambassador' },
    growth: { role: 'ambassador' },
    partnerSpace: { role: 'partner' },
    admin: { role: 'admin' },
  },

  check(action) {
    const rule = this.RULES[action] || {};
    const u = DEMO.me;

    if (u.role === 'admin') return { ok: true };

    if (rule.role && u.role !== rule.role) {
      return {
        ok: false, reason: 'need_role',
        need: ROLE_LABEL[rule.role] || rule.role,
        hint: rule.role === 'ambassador'
          ? 'Стать амбассадором можно по заявке — пришлём ссылку и условия.'
          : 'Раздел для заведений CITY CODE.',
      };
    }
    if (rule.minRank) {
      const need = this.RANKS.indexOf(rule.minRank);
      const has = this.RANKS.indexOf(u.rank);
      if (has < need) {
        return {
          ok: false, reason: 'low_rank', need: `ранг «${rule.minRank}»`,
          hint: 'Набери XP в городских активностях — это бесплатно.',
        };
      }
    }
    if (rule.membership && u.membership !== rule.membership) {
      return {
        ok: false, reason: 'need_membership',
        need: MEMBERSHIP_LABEL[rule.membership] || rule.membership,
        hint: 'Оформить можно в разделе клуба.',
      };
    }
    return { ok: true };
  },

  explain(action) {
    const r = this.check(action);
    if (r.ok) return '';
    if (r.reason === 'need_role') return `Доступно: ${r.need}. ${r.hint}`;
    if (r.reason === 'low_rank') return `Нужен ${r.need}. ${r.hint}`;
    return `Нужно членство ${r.need}. ${r.hint}`;
  },
};

const ROLE_LABEL = {
  resident: 'Житель', ambassador: 'Амбассадор', partner: 'Партнёр', admin: 'Администратор',
};
const MEMBERSHIP_LABEL = { none: 'без членства', basic: 'Basic', founders: 'Founders' };

/* ═══════════════════════ 3. УТИЛИТЫ ═══════════════════════ */

const fmt = {
  num: (n) => Math.round(n).toLocaleString('ru-RU').replace(/,/g, ' '),
  money: (n) => Math.round(n).toLocaleString('ru-RU').replace(/,/g, ' ') + ' ₽',
  dist: (m) => (m < 1000 ? `${m} м` : `${(m / 1000).toFixed(1).replace('.', ',')} км`),
};

const $ = (sel, root) => (root || document).querySelector(sel);
const $$ = (sel, root) => [...(root || document).querySelectorAll(sel)];

function el(tag, attrs, children) {
  const node = document.createElement(tag);
  if (attrs) for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') node.className = v;
    else if (k === 'html') node.innerHTML = v;
    else if (k.startsWith('data-')) node.setAttribute(k, v);
    else node[k] = v;
  }
  if (children) [].concat(children).forEach((c) =>
    node.appendChild(typeof c === 'string' ? document.createTextNode(c) : c));
  return node;
}

function haptic(kind = 'light') {
  try {
    const hf = window.Telegram?.WebApp?.HapticFeedback;
    if (hf) {
      if (kind === 'success') hf.notificationOccurred('success');
      else if (kind === 'warn') hf.notificationOccurred('warning');
      else hf.impactOccurred('light');
      return;
    }
    if (navigator.vibrate) navigator.vibrate(kind === 'success' ? [8, 40, 8] : 6);
  } catch (_) {}
}

const reduceMotion = () =>
  window.matchMedia('(prefers-reduced-motion: reduce)').matches;

/* Показ элементов: сначала кадр без класса, потом класс — иначе
   transition не срабатывает. Но если что-то пойдёт не так, содержимое
   всё равно обязано быть видимым: никогда не оставляем экран пустым. */
function reveal(scope) {
  const items = $$('[data-reveal]', scope || document);
  items.forEach((node, i) => node.style.setProperty('--i', i));
  const go = () => items.forEach((node) => node.classList.add('in'));
  if (reduceMotion()) return go();
  requestAnimationFrame(() => requestAnimationFrame(go));
  setTimeout(go, 400); // страховка
}

let toastTimer = null;
function toast(message, kind = 'ok') {
  let host = $('.cc-toast-host');
  if (!host) {
    host = el('div', { class: 'cc-toast-host' });
    document.body.appendChild(host);
  }
  host.innerHTML = '';
  const node = el('div', { class: 'cc-toast ' + kind }, message);
  host.appendChild(node);
  requestAnimationFrame(() => node.classList.add('show'));
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    node.classList.remove('show');
    setTimeout(() => node.remove(), 260);
  }, 2400);
  haptic(kind === 'ok' ? 'success' : 'warn');
}

/* ═══════════════════════ 4. НАВИГАЦИЯ ═══════════════════════ */

const App = {
  stack: ['home'],
  root: null,
  history: [],

  start(rootSel) {
    this.root = $(rootSel);
    window.addEventListener('popstate', () => {
      if (this.stack.length > 1) this.stack.pop();
      this.paint();
    });
    this.paint();
  },

  go(screen) {
    if (this.stack[this.stack.length - 1] === screen) return;
    this.stack.push(screen);
    this.paint();
    haptic('light');
  },

  back() {
    if (this.stack.length <= 1) return;
    this.stack.pop();
    this.paint();
    haptic('light');
  },

  current() {
    return this.stack[this.stack.length - 1];
  },

  paint() {
    const screen = this.current();
    this.root.dataset.screen = screen;
    this.root.innerHTML = render(screen);
    bind(this.root);
    reveal(this.root);
    this.root.scrollTop = 0;
  },
};

/* ═══════════════════════ 5. КОМПОНЕНТЫ ═══════════════════════ */

const CM = {
  /* полоса прогресса */
  bar(pct, cls = '') {
    return `<div class="cc-bar ${cls}"><i style="width:${Math.min(100, Math.max(0, pct))}%"></i></div>`;
  },

  /* шапка экрана */
  head(label, title, opts = {}) {
    const back = opts.back !== false
      ? `<button class="cc-back" data-back aria-label="Назад">
           <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
             <path d="M11 3L5 9l6 6" fill="none" stroke="currentColor" stroke-width="1.4"/>
           </svg>
         </button>` : '';
    return `<header class="cc-head" data-reveal>
      <div class="cc-head-row">${back}<span class="label">${label}</span></div>
      <h1 class="cc-h1">${title}</h1>
    </header>`;
  },

  /* закрытый раздел: показываем структуру и объясняем условие */
  locked(action, title, note) {
    const r = ACCESS.check(action);
    return `<div class="cc-locked" data-reveal>
      <div class="label">${title}</div>
      <p class="lk-note">${note}</p>
      <div class="cc-locked-band">
        <span class="tag">${r.need || 'закрыто'}</span>
        <span class="txt">${ACCESS.explain(action)}</span>
      </div>
      <button class="cc-howto" data-howto="${action}">Как получить →</button>
    </div>`;
  },

  /* строка-метрика */
  stat(label, value, sub) {
    return `<div class="cc-stat">
      <div class="label">${label}</div>
      <div class="num cc-stat-v">${value}</div>
      ${sub ? `<div class="cc-stat-s">${sub}</div>` : ''}
    </div>`;
  },
};

/* ═══════════════════════ 6. ЭКРАНЫ ═══════════════════════ */

/* ── ГЛАВНАЯ ── */
function screenHome() {
  const u = DEMO.me;
  const toNext = u.nextRank.need - u.xp;
  const pct = Math.round((u.xp / u.nextRank.need) * 100);

  const nav = [
    ['passport', 'Паспорт', `${fmt.num(u.xp)} XP`],
    ['partners', 'Партнёры', `${DEMO.partners.length} мест`],
    ['wallet', 'Кошелёк', `${fmt.num(DEMO.wallet.points)} баллов`],
    ['growth', 'Рост', ACCESS.check('growth').ok ? `${DEMO.growth.invited} приглашено` : 'закрыто'],
    ['perks', 'Привилегии', u.membership === 'founders' ? 'Founders' : 'базовые'],
    ['partnerSpace', 'Кабинет', ACCESS.check('partnerSpace').ok ? 'открыт' : 'партнёрам'],
  ];

  return `
  <div class="cc-screen home">
    <div class="hm-top" data-reveal>
      <div class="hm-mark"><i></i>CITY CODE</div>
      <div class="hm-coords label">44°36′N · 33°31′E</div>
    </div>

    <div class="hm-hero" data-reveal>
      <div class="label">Севастополь · клубный вход</div>
      <h1 class="hm-title">${u.name.split(' ')[0]},<br>твой город<br><em>открыт.</em></h1>
    </div>

    <button class="hm-passport" data-go="passport" data-reveal>
      <div class="hp-left">
        <div class="label">Паспорт</div>
        <div class="hp-id num">${u.passportId}</div>
        <div class="hp-rank">${u.rank}${u.membership === 'founders' ? ' · Founders' : ''}</div>
      </div>
      <div class="hp-right">
        <div class="num hp-xp">${fmt.num(u.xp)}</div>
        <div class="label">XP</div>
      </div>
      <div class="hp-progress">
        ${CM.bar(pct)}
        <div class="hp-cap">
          <span>до ${u.nextRank.name}</span>
          <span class="num">${fmt.num(toNext)} XP</span>
        </div>
      </div>
    </button>

    <nav class="hm-nav" data-reveal>
      ${nav.map(([id, title, sub], i) => {
        const locked = !ACCESS.check(id).ok;
        return `<button class="hm-node${locked ? ' locked' : ''}" data-go="${id}">
          <span class="hn-num num">${String(i + 1).padStart(2, '0')}</span>
          <span class="hn-title">${title}</span>
          <span class="hn-sub">${sub}</span>
        </button>`;
      }).join('')}
    </nav>
  </div>`;
}

/* ── ПАСПОРТ ── */
function screenPassport() {
  const u = DEMO.me;
  const toNext = u.nextRank.need - u.xp;
  const pct = Math.round((u.xp / u.nextRank.need) * 100);

  return `
  <div class="cc-screen">
    ${CM.head('Паспорт', 'Твоя карта<br>в городе')}

    <div class="ps-card" id="psCard" data-reveal>
      <div class="ps-head">
        <div>
          <div class="label">CITY CODE · членский паспорт</div>
          <div class="ps-name">${u.name}</div>
        </div>
        <div class="ps-badge">
          <div class="num">${u.passportId.split('-')[1]}</div>
          <div class="label">ID</div>
        </div>
      </div>

      <div class="ps-grid">
        <div><div class="label">Ранг</div><div class="ps-v">${u.rank}</div></div>
        <div><div class="label">Членство</div><div class="ps-v">${MEMBERSHIP_LABEL[u.membership]}</div></div>
        <div><div class="label">С нами с</div><div class="ps-v num">${u.since}</div></div>
      </div>

      <div class="ps-progress">
        ${CM.bar(pct)}
        <div class="ps-cap">
          <span class="num">${fmt.num(u.xp)} XP</span>
          <span>${fmt.num(toNext)} до «${u.nextRank.name}»</span>
        </div>
      </div>

      <button class="ps-qr-btn" id="psQrBtn">
        <span>Показать QR</span>
        <span class="label">для подтверждения визита</span>
      </button>

      <div class="ps-qr" id="psQr" hidden>
        <div class="qr-grid">${qrCells(u.passportId)}</div>
        <div class="ps-qr-cap label">${u.passportId} · нажми, чтобы скрыть</div>
      </div>
    </div>

    <div class="ps-note" data-reveal>
      <div class="label">Как это работает</div>
      <p>Паспорт хранит XP и подтверждает членство. Визиты в заведения отмечаются
      отдельно — они не меняют паспорт, а начисляют баллы.</p>
    </div>
  </div>`;
}

/* QR рисуем из идентификатора: не картинка, а графика. */
function qrCells(seed) {
  let h = 0;
  for (let i = 0; i < seed.length; i++) h = (h * 31 + seed.charCodeAt(i)) & 0xffffffff;
  const N = 11;
  let out = '';
  for (let y = 0; y < N; y++) {
    for (let x = 0; x < N; x++) {
      h = (h * 1103515245 + 12345) & 0x7fffffff;
      const corner = (x < 3 && y < 3) || (x > N - 4 && y < 3) || (x < 3 && y > N - 4);
      const on = corner ? true : (h >> 12) % 100 > 52;
      out += `<i${on ? ' class="on"' : ''}></i>`;
    }
  }
  return out;
}

/* ── ПАРТНЁРЫ ── */
function screenPartners() {
  return `
  <div class="cc-screen">
    ${CM.head('Партнёры', 'Места, которые<br>тебя знают')}

    <div class="pt-intro" data-reveal>
      <p>${DEMO.partners.length} заведений в программе. Паспорт даёт привилегию,
      покупка — баллы.</p>
    </div>

    <div class="pt-list">
      ${DEMO.partners.map((p) => `
        <button class="pt-row" data-partner="${p.id}" data-reveal>
          <span class="pt-mark" style="--h:${p.hue}">${p.initial}</span>
          <span class="pt-body">
            <span class="pt-name">${p.name}</span>
            <span class="pt-meta">${p.cat} · ${fmt.dist(p.dist)}</span>
            <span class="pt-perk">${p.perks}</span>
          </span>
          <span class="pt-dist num">${fmt.dist(p.dist)}</span>
        </button>`).join('')}
    </div>
  </div>`;
}

/* ── КОШЕЛЁК: три счёта, у каждого свой характер ── */
function screenWallet() {
  const w = DEMO.wallet;
  const u = DEMO.me;
  const canPoints = ACCESS.check('wallet.rewards').ok;
  const canEarn = ACCESS.check('wallet.earnings').ok;
  const pct = Math.round((u.xp / u.nextRank.need) * 100);

  const earningsBlock = canEarn ? `
    <section class="wa-account wa-earn" data-reveal>
      <div class="acc-top">
        <span class="label">Заработок</span>
        <span class="acc-badge">амбассадор</span>
      </div>
      <div class="acc-value num">${fmt.money(w.earnings.accrued)}</div>
      <div class="acc-sub">начислено за всё время</div>
      <div class="earn-rows">
        <div><span>В ожидании</span><b class="num">${fmt.money(w.earnings.pending)}</b></div>
        <div><span>Выплачено</span><b class="num">${fmt.money(w.earnings.paid)}</b></div>
      </div>
      <div class="acc-flag">выводится на карту · не переводится в баллы</div>
    </section>` : `
    <section class="wa-account wa-earn locked" data-reveal>
      <div class="acc-top">
        <span class="label">Заработок</span>
        <span class="acc-badge">амбассадорам</span>
      </div>
      <p class="lk-note">${ACCESS.explain('wallet.earnings')}</p>
      <button class="cc-howto" data-howto="wallet.earnings">Как получить →</button>
    </section>`;

  const pointsBlock = canPoints ? `
    <section class="wa-account wa-points" data-reveal>
      <div class="acc-top"><span class="label">Баллы</span></div>
      <div class="acc-value num">${fmt.num(w.points)}</div>
      <div class="acc-sub">от партнёров · тратятся в заведениях</div>
    </section>` : `
    <section class="wa-account wa-points locked" data-reveal>
      <div class="acc-top"><span class="label">Баллы</span></div>
      <p class="lk-note">${ACCESS.explain('wallet.rewards')}</p>
    </section>`;

  return `
  <div class="cc-screen">
    ${CM.head('Кошелёк', 'Три счёта,<br>три правила')}

    <section class="wa-account wa-xp" data-reveal>
      <div class="acc-top">
        <span class="label">XP · прогресс</span>
        <span class="acc-badge outline">${u.rank}</span>
      </div>
      <div class="acc-value num">${fmt.num(w.xp)}</div>
      <div class="acc-sub">репутация в городе</div>
      <div class="wa-xp-bar">
        ${CM.bar(pct)}
        <div class="hp-cap"><span>${u.rank}</span><span class="num">${u.nextRank.need}</span></div>
      </div>
      <div class="acc-flag">не тратится · только растёт</div>
    </section>

    ${pointsBlock}
    ${earningsBlock}

    <div class="wa-legend" data-reveal>
      <div class="label">Правило клуба</div>
      <p>Счета не складываются и не конвертируются. XP — репутация,
      баллы — клиентские награды, заработок — партнёрские начисления.</p>
    </div>
  </div>`;
}

/* ── РОСТ ── */
function screenGrowth() {
  if (!ACCESS.check('growth').ok) {
    return `<div class="cc-screen">
      ${CM.head('Рост', 'Growth Hub')}
      ${CM.locked('growth', 'Закрытый раздел',
        'Партнёрские начисления, ссылка для приглашений и статистика привлечённых.')}
      ${growthPreview()}
    </div>`;
  }
  const g = DEMO.growth;
  return `
  <div class="cc-screen">
    ${CM.head('Рост', 'Твоя сеть<br>в городе')}

    <div class="gr-code" data-reveal>
      <div class="label">Твой код</div>
      <div class="gr-link-row">
        <code>${g.code}</code>
        <button class="gr-copy" data-copy="${g.link}">Копировать</button>
      </div>
      <div class="gr-link-sub">${g.link}</div>
    </div>

    <div class="gr-stats" data-reveal>
      ${CM.stat('Приглашено', fmt.num(g.invited), 'перешли по ссылке')}
      ${CM.stat('Купили', fmt.num(g.buyers), 'стали клиентами')}
      ${CM.stat('Оборот', fmt.money(g.turnover), 'принесено партнёрам')}
    </div>

    <div class="gr-money" data-reveal>
      <div class="label">Начисления</div>
      <div class="gr-money-row">
        <div><span>Начислено</span><b class="num">${fmt.money(g.accrued)}</b></div>
        <div><span>Выплачено</span><b class="num">${fmt.money(g.paid)}</b></div>
        <div class="gr-avail"><span>К выплате</span><b class="num">${fmt.money(g.accrued - g.paid)}</b></div>
      </div>
    </div>

    <div class="gr-timeline" data-reveal>
      <div class="label">События</div>
      ${DEMO.events.map((e) => `
        <div class="gr-ev">
          <span class="ev-t num">${e.t}</span>
          <span class="ev-body">
            <span class="ev-title">${e.title}</span>
            <span class="ev-sub">${e.sub}</span>
          </span>
          ${e.amount ? `<span class="ev-amt num kind-${e.kind}">${e.amount}</span>` : '<span></span>'}
        </div>`).join('')}
    </div>
  </div>`;
}

/* что видно в закрытом Growth: структура, но без чужих цифр */
function growthPreview() {
  return `<div class="gr-preview" data-reveal>
    <div class="gp-row"><span>Ссылка для приглашений</span><b class="mask">••••••</b></div>
    <div class="gp-row"><span>Приглашённые</span><b class="mask">••</b></div>
    <div class="gp-row"><span>Начисления</span><b class="mask">•••• ₽</b></div>
    <p class="gp-note">Цифры появятся, когда откроется доступ. Чужие данные не показываем.</p>
  </div>`;
}

/* ── ПРИВИЛЕГИИ ── */
function screenPerks() {
  const founders = ACCESS.check('perks.founders').ok;
  return `
  <div class="cc-screen">
    ${CM.head('Привилегии', 'Что даёт<br>паспорт')}

    ${founders ? '' : `<div class="cc-locked-band" data-reveal>
      <span class="tag">Founders</span>
      <span class="txt">${ACCESS.explain('perks.founders')}</span>
    </div>`}

    <div class="pk-list">
      ${DEMO.perks.map((p) => {
        const locked = p.tag === 'Founders' && !founders;
        return `<div class="pk-row${locked ? ' locked' : ''}" data-reveal>
          <span class="pk-tag label">${p.tag}</span>
          <span class="pk-body">
            <span class="pk-title">${p.title}</span>
            <span class="pk-where">${p.where}</span>
          </span>
          <span class="pk-state">${locked ? 'закрыто' : 'активно'}</span>
        </div>`;
      }).join('')}
    </div>
  </div>`;
}

/* ── КАБИНЕТ ПАРТНЁРА ── */
function screenPartnerSpace() {
  if (!ACCESS.check('partnerSpace').ok) {
    return `<div class="cc-screen">
      ${CM.head('Кабинет', 'Partner Workspace')}
      ${CM.locked('partnerSpace', 'Раздел для заведений',
        'Подтверждение покупок, статистика визитов и настройки программы лояльности.')}
      <div class="gr-preview" data-reveal>
        <div class="gp-row"><span>Оборот за месяц</span><b class="mask">••••• ₽</b></div>
        <div class="gp-row"><span>Подтверждений</span><b class="mask">••</b></div>
        <div class="gp-row"><span>Клиентов</span><b class="mask">••</b></div>
        <p class="gp-note">Коммерческая статистика видна только партнёру.</p>
      </div>
    </div>`;
  }
  return `<div class="cc-screen">${CM.head('Кабинет', 'Partner Workspace')}
    <div class="gr-preview" data-reveal><p class="gp-note">Демонстрация: здесь будет статистика заведения.</p></div>
  </div>`;
}

/* ═══════════════════════ 7. РЕНДЕР ═══════════════════════ */

const SCREENS = {
  home: screenHome,
  passport: screenPassport,
  partners: screenPartners,
  wallet: screenWallet,
  growth: screenGrowth,
  perks: screenPerks,
  partnerSpace: screenPartnerSpace,
};

function render(screen) {
  const fn = SCREENS[screen] || SCREENS.home;
  return fn();
}

/* ═══════════════════════ 8. СОБЫТИЯ ═══════════════════════ */

function bind(root) {
  $$('[data-go]', root).forEach((node) =>
    node.addEventListener('click', (e) => {
      e.stopPropagation();
      App.go(node.dataset.go);
    }));

  $$('[data-back]', root).forEach((node) =>
    node.addEventListener('click', (e) => {
      e.stopPropagation();
      App.back();
    }));

  $$('[data-copy]', root).forEach((node) =>
    node.addEventListener('click', async () => {
      const text = node.dataset.copy;
      try {
        await navigator.clipboard.writeText(text);
        toast('Ссылка скопирована');
      } catch (_) {
        toast('Не удалось скопировать', 'warn');
      }
    }));

  $$('[data-howto]', root).forEach((node) =>
    node.addEventListener('click', () => {
      toast(ACCESS.explain(node.dataset.howto), 'warn');
    }));

  $$('[data-partner]', root).forEach((node) =>
    node.addEventListener('click', () => openPartner(node.dataset.partner)));

  const qrBtn = $('#psQrBtn', root);
  if (qrBtn) {
    qrBtn.addEventListener('click', () => {
      const qr = $('#psQr', root);
      const isHidden = qr.hasAttribute('hidden');
      if (isHidden) qr.removeAttribute('hidden');
      else qr.setAttribute('hidden', '');
      qrBtn.querySelector('span').textContent = isHidden ? 'Скрыть QR' : 'Показать QR';
      haptic('light');
    });
  }
}

/* шторка партнёра */
function openPartner(id) {
  const p = DEMO.partners.find((x) => x.id === id);
  if (!p) return;
  let host = $('#sheet');
  host.innerHTML = `
    <div class="sh-veil" data-sh-close></div>
    <div class="sh-panel">
      <div class="sh-mark" style="--h:${p.hue}">${p.initial}</div>
      <div class="label">${p.cat} · ${fmt.dist(p.dist)}</div>
      <h2 class="sh-title">${p.name}</h2>
      <p class="sh-story">${p.story}</p>
      <div class="sh-rows">
        <div><span>Программа</span><b>${p.budget}% от чека</b></div>
        <div><span>Вознаграждение</span><b>${p.reward}</b></div>
        <div><span>Привилегия</span><b>${p.perks}</b></div>
      </div>
      <button class="sh-cta" data-sh-checkin>Отметить визит →</button>
      <button class="sh-close" data-sh-close>Закрыть</button>
    </div>`;
  host.setAttribute('aria-hidden', 'false');
  requestAnimationFrame(() => host.classList.add('open'));

  const close = () => {
    host.classList.remove('open');
    setTimeout(() => {
      host.innerHTML = '';
      host.setAttribute('aria-hidden', 'true');
    }, 300);
  };
  $$('[data-sh-close]', host).forEach((n) => n.addEventListener('click', close));
  $('[data-sh-checkin]', host).addEventListener('click', () => {
    close();
    setTimeout(() => toast('Визит отмечен — подтвердят у стойки'), 320);
  });
}

/* ═══════════════════════ 9. СТАРТ ═══════════════════════ */

function init() {
  try {
    const tg = window.Telegram?.WebApp;
    if (tg) {
      tg.ready();
      tg.expand();
      if (tg.setHeaderColor) tg.setHeaderColor('#efe9df');
      if (tg.setBackgroundColor) tg.setBackgroundColor('#efe9df');
    }
  } catch (_) {}

  const vv = window.visualViewport;
  if (vv) {
    const set = () => document.documentElement.style.setProperty('--cc-vh', vv.height + 'px');
    set();
    vv.addEventListener('resize', set);
  }

  App.start('#app');
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init);
} else {
  init();
}
