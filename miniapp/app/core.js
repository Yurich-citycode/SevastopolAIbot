/* CITY CODE 2.0 — ядро Mini App.

ГЛАВНОЕ ПРО ДОСТУП (по ТЗ):
  три независимых параметра — CITY RANK (XP), MEMBERSHIP, USER ROLE —
  определяют, что человеку открыто. Их нельзя сливать в один уровень.

  Три условных раздела — по типу человека:
    MEMBER    — клуб участника: условия по рангу и членству
    AMBASSADOR — Growth Hub: только амбассадору
    PARTNER   — Workspace: только партнёру

  Закрытый раздел НЕ прячется: видно, что он есть, кому он и что нужно.

Демо-режим: переключатель людей вверху главной. В продакшене его нет —
  профиль приходит с сервера (initData), см. citycode_api.py.
*/

'use strict';

/* ══════════════════ ДЕМО: люди, чтобы увидеть концепт ══════════════════
   Один и тот же интерфейс, разные люди — разные разделы.
   Ровно то, что должно быть видно. */

const DEMO_PEOPLE = {
  newcomer: {
    key: 'newcomer', chip: 'Новый',
    name: 'Артём К.', passportId: 'CC-104772', since: '2026',
    xp: 120, rank: 'Гость',
    membership: 'none', membershipUntil: '',
    role: 'resident',
  },
  resident: {
    key: 'resident', chip: 'Житель',
    name: 'Вероника Д.', passportId: 'CC-069921', since: '2024',
    xp: 640, rank: 'Житель',
    membership: 'none', membershipUntil: '',
    role: 'resident',
  },
  basic: {
    key: 'basic', chip: 'Basic',
    name: 'Мария Л.', passportId: 'CC-083310', since: '2025',
    xp: 240, rank: 'Гость',
    membership: 'basic', membershipUntil: '14 марта 2027',
    role: 'resident',
  },
  founders: {
    key: 'founders', chip: 'Founders',
    name: 'Илья Р.', passportId: 'CC-041208', since: '2023',
    xp: 2140, rank: 'Проводник',
    membership: 'founders', membershipUntil: 'бессрочно',
    role: 'resident',
  },
  ambassador: {
    key: 'ambassador', chip: 'Амбассадор',
    name: 'Дина С.', passportId: 'CC-057734', since: '2024',
    xp: 4120, rank: 'Амбассадор',
    membership: 'basic', membershipUntil: '02 июня 2027',
    role: 'ambassador',
  },
  partner: {
    key: 'partner', chip: 'Партнёр',
    name: 'Кофейня «Арка»', passportId: 'PT-a91f', since: '2025',
    xp: 310, rank: 'Житель',
    membership: 'none', membershipUntil: '',
    role: 'partner',
  },
};

/* Демо-режим включается ТОЛЬКО адресом ?demo=1.
   По умолчанию — выключен: приложение показывает одного человека
   (настоящего, когда подключим backend) и никаких чужих профилей. */
const DEMO_MODE = new URLSearchParams(location.search).has('demo');

let ME = DEMO_PEOPLE.resident;

/* ══════════════════ ШКАЛЫ ══════════════════ */

const RANKS = [
  { name: 'Гость', at: 0 },
  { name: 'Житель', at: 300 },
  { name: 'Исследователь', at: 800 },
  { name: 'Проводник', at: 2000 },
  { name: 'Амбассадор', at: 4000 },
  { name: 'Легенда', at: 7000 },
];

const ROLE_LABEL = {
  resident: 'Resident',
  ambassador: 'Ambassador',
  partner: 'Partner',
  admin: 'Admin',
};

const MEMBERSHIP_LABEL = {
  none: 'Нет',
  basic: 'Basic',
  founders: 'Founders',
};

/* ══════════════════ ПРАВИЛА ══════════════════
   Одна таблица. Условия внутри правила — И.
   anyOf — достаточно одного из вложенных условий (комбинация «или»). */

const RULES = {
  /* общее — всем */
  passport: {},
  partners: {},
  perks: {},

  /* Member Club: ранг Житель ИЛИ платное членство.
     Это и есть комбинация двух осей — по отдельности ни одна не даёт. */
  member: {
    anyOf: [
      { minRank: 'Житель' },
      { membership: ['basic', 'founders'] },
    ],
  },

  /* Founders-зона: только членство */
  'perks.founders': { membership: ['founders'] },
  'member.founders': { membership: ['founders'] },

  /* кошелёк */
  wallet: {},
  'wallet.points': { minRank: 'Житель' },
  'wallet.earnings': { role: 'ambassador' },

  /* три условных раздела */
  growth: { role: 'ambassador' },
  partnerSpace: { role: 'partner' },

  /* служебное */
  admin: { role: 'admin' },
};

/* ══════════════════ ПРОВЕРКА ДОСТУПА ══════════════════
   Та же логика, что в citycode_access.py. На фронте — только для показа.
   Решение принимает сервер. */

const Access = {
  rankIndex(name) {
    return RANKS.findIndex((r) => r.name === name);
  },

  nextRank() {
    const i = this.rankIndex(ME.rank);
    const next = RANKS[i + 1];
    return next ? { name: next.name, need: next.at } : null;
  },

  /* проверка одного условия; null = прошло */
  _test(rule, person) {
    if (rule.role && person.role !== rule.role) {
      return {
        reason: 'need_role',
        need: ROLE_LABEL[rule.role] || rule.role,
        hint: HINT_ROLE[rule.role] || '',
      };
    }
    if (rule.minRank) {
      const has = this.rankIndex(person.rank);
      const need = this.rankIndex(rule.minRank);
      if (has < need) {
        return {
          reason: 'low_rank',
          need: `ранг «${rule.minRank}»`,
          hint: `Набери XP в городских активностях — это бесплатно.`,
        };
      }
    }
    if (rule.membership) {
      const plans = [].concat(rule.membership);
      if (!plans.includes(person.membership)) {
        return {
          reason: 'need_membership',
          need: plans.map((p) => MEMBERSHIP_LABEL[p]).join(' или '),
          hint: 'Оформить можно в разделе клуба.',
        };
      }
    }
    return null;
  },

  check(action, person) {
    const p = person || ME;
    const rule = RULES[action];
    if (!rule) return { ok: false, reason: 'unknown', need: '', hint: '' };

    if (p.role === 'admin') return { ok: true };

    if (rule.anyOf) {
      let first = null;
      for (const sub of rule.anyOf) {
        const fail = this._test(sub, p);
        if (!fail) return { ok: true };
        if (!first) first = fail;
      }
      return { ok: false, ...first, anyOf: rule.anyOf };
    }

    const fail = this._test(rule, p);
    return fail ? { ok: false, ...fail } : { ok: true };
  },

  explain(action, person) {
    const p = person || ME;
    const r = this.check(action, p);
    if (r.ok) return '';

    if (r.reason === 'need_role') {
      return `Доступно роли ${r.need}. ${r.hint}`;
    }
    if (r.reason === 'low_rank') {
      return `Нужен ${r.need}. ${r.hint}`;
    }
    if (r.reason === 'need_membership') {
      return `Доступно с членством ${r.need}. ${r.hint}`;
    }
    if (r.anyOf) {
      return 'Нужен ранг «Житель» или членство Basic. ' + r.hint;
    }
    return 'Раздел недоступен.';
  },

  /* короткая метка условия для закрытого раздела */
  needLabel(action, person) {
    const p = person || ME;
    const rule = RULES[action];
    if (!rule) return '—';
    if (rule.role) return ROLE_LABEL[rule.role];
    if (rule.membership) return [].concat(rule.membership).map((m) => MEMBERSHIP_LABEL[m]).join('/');
    if (rule.minRank) return rule.minRank;
    if (rule.anyOf) return 'Ранг или членство';
    return '—';
  },
};

const HINT_ROLE = {
  ambassador: 'Стать амбассадором можно по заявке — пришлём ссылку и условия.',
  partner: 'Раздел для заведений CITY CODE. Подключение — через администратора.',
  admin: 'Служебный раздел.',
};

/* ══════════════════ ДАННЫЕ ══════════════════ */

const DATA = {
  wallet: {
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
  ],
  perks: [
    { title: 'Скидка 10%', where: 'Кофейня «Арка»', tag: 'по паспорту', need: null },
    { title: 'Столик вне очереди', where: 'Ресторан «Бухта»', tag: 'по паспорту', need: null },
    { title: 'Дегустация', where: 'Винодельня «Ласпи»', tag: 'Founders', need: 'perks.founders' },
    { title: 'Закрытые чтения', where: 'Книжный «Порт»', tag: 'по паспорту', need: null },
    { title: 'Гостевой пропуск +1', where: 'CITY CODE', tag: 'Founders', need: 'perks.founders' },
  ],
  growth: {
    code: 'ccdb08fd',
    link: 'https://t.me/SevastopolAIBot?start=ccdb08fd',
    invited: 24, buyers: 11, turnover: 38450, accrued: 4200, paid: 2100,
  },
  /* Member Club: что даёт ранг и что даёт членство — раздельно */
  memberClub: [
    { title: 'Привилегии по паспорту', axis: 'всем', need: null },
    { title: 'Баллы у партнёров', axis: 'CITY RANK', need: 'wallet.points' },
    { title: 'Приоритет брони', axis: 'MEMBERSHIP', need: 'member' },
    { title: 'Founders-зона', axis: 'MEMBERSHIP', need: 'member.founders' },
    { title: 'Гостевой пропуск +1', axis: 'MEMBERSHIP', need: 'member.founders' },
    { title: 'Закрытые события клуба', axis: 'MEMBERSHIP', need: 'member' },
  ],
};

/* ══════════════════ УТИЛИТЫ ══════════════════ */

const fmt = {
  num: (n) => Math.round(n).toLocaleString('ru-RU').replace(/,/g, ' '),
  money: (n) => Math.round(n).toLocaleString('ru-RU').replace(/,/g, ' ') + ' ₽',
  dist: (m) => (m < 1000 ? `${m} м` : `${(m / 1000).toFixed(1).replace('.', ',')} км`),
};

const $ = (sel, root) => (root || document).querySelector(sel);
const $$ = (sel, root) => [...(root || document).querySelectorAll(sel)];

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

function reveal(scope) {
  const items = $$('[data-reveal]', scope || document);
  items.forEach((n, i) => n.style.setProperty('--i', i));
  const go = () => items.forEach((n) => n.classList.add('in'));
  if (reduceMotion()) return go();
  requestAnimationFrame(() => requestAnimationFrame(go));
  setTimeout(go, 400);
}

let toastTimer = null;
function toast(message, kind = 'ok') {
  let host = $('.cc-toast-host');
  if (!host) {
    host = document.createElement('div');
    host.className = 'cc-toast-host';
    document.body.appendChild(host);
  }
  host.innerHTML = '';
  const node = document.createElement('div');
  node.className = 'cc-toast ' + kind;
  node.textContent = message;
  host.appendChild(node);
  requestAnimationFrame(() => node.classList.add('show'));
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    node.classList.remove('show');
    setTimeout(() => node.remove(), 260);
  }, 2600);
  haptic(kind === 'ok' ? 'success' : 'warn');
}

/* ══════════════════ НАВИГАЦИЯ ══════════════════ */

const App = {
  stack: ['home'],
  root: null,

  start(sel) {
    this.root = $(sel);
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

  current() { return this.stack[this.stack.length - 1]; },

  paint() {
    const screen = this.current();
    this.root.dataset.screen = screen;
    this.root.innerHTML = render(screen);
    bind(this.root);
    reveal(this.root);
    window.scrollTo(0, 0);
  },

  /* смена демо-человека: пересобрать текущий экран */
  switchPerson(key) {
    ME = DEMO_PEOPLE[key];
    this.paint();
    haptic('light');
  },
};

/* ══════════════════ КОМПОНЕНТЫ ══════════════════ */

const CM = {
  bar(pct) {
    return `<div class="cc-bar"><i style="width:${Math.min(100, Math.max(0, pct))}%"></i></div>`;
  },

  head(label, title, opts = {}) {
    const back = opts.back === false ? '' : `
      <button class="cc-back" data-back aria-label="Назад">
        <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
          <path d="M11 3L5 9l6 6" fill="none" stroke="currentColor" stroke-width="1.4"/>
        </svg>
      </button>`;
    return `<header class="cc-head" data-reveal>
      <div class="cc-head-row">${back}<span class="label">${label}</span></div>
      <h1 class="cc-h1">${title}</h1>
    </header>`;
  },

  /* Переключатель людей. Появляется ТОЛЬКО в демо-режиме:
     без ?demo=1 его нет вообще — иначе человек увидит чужие профили. */
  switcher() {
    if (!DEMO_MODE) return '';
    const chips = Object.values(DEMO_PEOPLE).map((p) => `
      <button class="sw-chip${p.key === ME.key ? ' on' : ''}" data-person="${p.key}">
        ${p.chip}
      </button>`).join('');
    return `<div class="sw-wrap" data-reveal>
      <div class="sw-head">
        <span class="label">Демо · смотреть как</span>
        <span class="sw-note">один экран, разные люди</span>
      </div>
      <div class="sw-chips">${chips}</div>
    </div>`;
  },

  /* три оси — всегда отдельно, никогда не сливаются */
  axes(compact) {
    const next = Access.nextRank();
    const pct = next ? Math.round((ME.xp / next.need) * 100) : 100;

    return `<div class="ax-set${compact ? ' compact' : ''}" data-reveal>
      <div class="ax">
        <div class="ax-head">
          <span class="ax-name">CITY RANK</span>
          <span class="ax-src">из XP</span>
        </div>
        <div class="ax-val">${ME.rank}</div>
        ${next ? `
          <div class="ax-bar">${CM.bar(pct)}</div>
          <div class="ax-cap"><span class="num">${fmt.num(ME.xp)} XP</span><span>${fmt.num(next.need)} до «${next.name}»</span></div>
        ` : `<div class="ax-cap"><span class="num">${fmt.num(ME.xp)} XP · максимум</span></div>`}
      </div>

      <div class="ax">
        <div class="ax-head">
          <span class="ax-name">MEMBERSHIP</span>
          <span class="ax-src">оплата и срок</span>
        </div>
        <div class="ax-val">${MEMBERSHIP_LABEL[ME.membership]}</div>
        <div class="ax-cap">${ME.membership === 'none'
          ? 'членство не оформлено'
          : `действует ${ME.membershipUntil}`}</div>
      </div>

      <div class="ax">
        <div class="ax-head">
          <span class="ax-name">USER ROLE</span>
          <span class="ax-src">назначает клуб</span>
        </div>
        <div class="ax-val">${ROLE_LABEL[ME.role]}</div>
        <div class="ax-cap">${ROLE_NOTE[ME.role]}</div>
      </div>
    </div>`;
  },

  locked(action, title, note) {
    return `<div class="cc-locked" data-reveal>
      <div class="cc-locked-band">
        <span class="tag">${Access.needLabel(action)}</span>
        <span class="txt">${Access.explain(action)}</span>
      </div>
      <p class="lk-note">${note}</p>
      <button class="cc-howto" data-howto="${action}">Как получить →</button>
    </div>`;
  },

  stat(label, value, sub) {
    return `<div class="cc-stat">
      <div class="label">${label}</div>
      <div class="num cc-stat-v">${value}</div>
      ${sub ? `<div class="cc-stat-s">${sub}</div>` : ''}
    </div>`;
  },
};

const ROLE_NOTE = {
  resident: 'участник клуба',
  ambassador: 'ведёт людей в город',
  partner: 'заведение программы',
  admin: 'служебный доступ',
};

/* ══════════════════ ЭКРАНЫ ══════════════════ */

/* ─── ГЛАВНАЯ ─── */
function screenHome() {
  const next = Access.nextRank();
  const toNext = next ? next.need - ME.xp : 0;

  /* три условных раздела — по типу человека */
  const sections = [
    {
      id: 'member', type: 'MEMBER', title: 'Member Club',
      note: 'ранг или членство',
    },
    {
      id: 'growth', type: 'AMBASSADOR', title: 'Growth Hub',
      note: 'партнёрские начисления',
    },
    {
      id: 'partnerSpace', type: 'PARTNER', title: 'Workspace',
      note: 'кабинет заведения',
    },
  ];

  return `
  <div class="cc-screen home">
    <div class="hm-top" data-reveal>
      <div class="hm-mark"><i></i>CITY CODE</div>
      <div class="hm-coords label">44°36′N · 33°31′E</div>
    </div>

    ${DEMO_MODE ? CM.switcher() : ''}

    <div class="hm-hero" data-reveal>
      <div class="label">Севастополь · клубный вход</div>
      <h1 class="hm-title">${ME.name.split(' ')[0]},<br>твой город<br><em>открыт.</em></h1>
    </div>

    <button class="hm-passport" data-go="passport" data-reveal>
      <div class="hp-left">
        <div class="label">Паспорт</div>
        <div class="hp-id num">${ME.passportId}</div>
        <div class="hp-rank">${ME.rank} · ${MEMBERSHIP_LABEL[ME.membership]} · ${ROLE_LABEL[ME.role]}</div>
      </div>
      <div class="hp-right">
        <div class="num hp-xp">${fmt.num(ME.xp)}</div>
        <div class="label">XP</div>
      </div>
      <div class="hp-progress">
        ${CM.bar(next ? Math.round((ME.xp / next.need) * 100) : 100)}
        <div class="hp-cap">
          <span>${next ? `до ${next.name}` : 'максимальный ранг'}</span>
          <span class="num">${next ? fmt.num(toNext) + ' XP' : '—'}</span>
        </div>
      </div>
    </button>

    <div class="hm-common" data-reveal>
      <div class="hm-sec-label"><span class="label">Для всех</span></div>
      <div class="hm-row">
        <button class="hm-tile" data-go="passport"><b>Паспорт</b><span>${fmt.num(ME.xp)} XP</span></button>
        <button class="hm-tile" data-go="partners"><b>Партнёры</b><span>${DATA.partners.length} мест</span></button>
        <button class="hm-tile" data-go="wallet"><b>Кошелёк</b><span>3 счёта</span></button>
        <button class="hm-tile" data-go="perks"><b>Привилегии</b><span>${Access.check('perks.founders').ok ? 'Founders' : 'базовые'}</span></button>
      </div>
    </div>

    <div class="hm-sections" data-reveal>
      <div class="hm-sec-label"><span class="label">Условные разделы</span><span class="hm-sec-note">каждому типу — своё</span></div>
      ${sections.map((s) => {
        const st = Access.check(s.id);
        return `<button class="hm-sec${st.ok ? '' : ' locked'}" data-go="${s.id}">
          <span class="hs-type label">${s.type}</span>
          <span class="hs-body">
            <span class="hs-title">${s.title}</span>
            <span class="hs-note">${st.ok ? s.note : Access.explain(s.id)}</span>
          </span>
          <span class="hs-state">${st.ok ? 'открыт' : 'закрыт'}</span>
        </button>`;
      }).join('')}
    </div>

    <button class="hm-matrix" data-go="matrix" data-reveal>
      <span class="label">Как устроен доступ</span>
      <span class="mx-link">Схема трёх осей →</span>
    </button>
  </div>`;
}

/* ─── ПАСПОРТ: три оси ─── */
function screenPassport() {
  return `
  <div class="cc-screen">
    ${CM.head('Паспорт', 'Твоя карта<br>в городе')}

    <div class="ps-card" data-reveal>
      <div class="ps-head">
        <div>
          <div class="label">CITY CODE · членский паспорт</div>
          <div class="ps-name">${ME.name}</div>
        </div>
        <div class="ps-badge">
          <div class="num">${ME.passportId.split('-')[1]}</div>
          <div class="label">ID</div>
        </div>
      </div>
      <div class="ps-since">с нами с <span class="num">${ME.since}</span></div>
    </div>

    ${CM.axes()}

    <button class="ps-qr-btn" id="psQrBtn" data-reveal>
      <span>Показать QR</span>
      <span class="label">подтверждение визита</span>
    </button>

    <div class="ps-qr" id="psQr" hidden>
      <div class="qr-grid">${qrCells(ME.passportId)}</div>
      <div class="ps-qr-cap label">${ME.passportId}</div>
    </div>

    <div class="ps-note" data-reveal>
      <div class="label">Три параметра — три источника</div>
      <p><b>Ранг</b> растёт от XP в городе. <b>Членство</b> оформляется и имеет срок.
      <b>Роль</b> назначает клуб. Они не складываются в один уровень: можно быть
      Проводником без членства или Basic с низким XP — и получить разное.</p>
    </div>
  </div>`;
}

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

/* ─── ПАРТНЁРЫ ─── */
function screenPartners() {
  return `
  <div class="cc-screen">
    ${CM.head('Партнёры', 'Места, которые<br>тебя знают')}
    <div class="pt-intro" data-reveal>
      <p>${DATA.partners.length} заведений в программе. Паспорт даёт привилегию,
      ${Access.check('wallet.points').ok ? 'покупка — баллы' : 'баллы откроются с рангом «Житель»'}.</p>
    </div>
    <div class="pt-list">
      ${DATA.partners.map((p) => `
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

/* ─── КОШЕЛЁК: три счёта ─── */
function screenWallet() {
  const canPoints = Access.check('wallet.points').ok;
  const canEarn = Access.check('wallet.earnings').ok;
  const next = Access.nextRank();
  const pct = next ? Math.round((ME.xp / next.need) * 100) : 100;

  return `
  <div class="cc-screen">
    ${CM.head('Кошелёк', 'Три счёта,<br>три правила')}

    <section class="wa-account wa-xp" data-reveal>
      <div class="acc-top">
        <span class="label">XP · прогресс</span>
        <span class="acc-badge outline">${ME.rank}</span>
      </div>
      <div class="acc-value num">${fmt.num(ME.xp)}</div>
      <div class="acc-sub">репутация в городе · от XP зависит ранг</div>
      <div class="wa-xp-bar">
        ${CM.bar(pct)}
        <div class="hp-cap"><span>${ME.rank}</span><span class="num">${next ? next.need : '—'}</span></div>
      </div>
      <div class="acc-flag">не тратится · не переводится в баллы</div>
    </section>

    ${canPoints ? `
    <section class="wa-account wa-points" data-reveal>
      <div class="acc-top"><span class="label">Баллы</span><span class="acc-badge">от партнёров</span></div>
      <div class="acc-value num">${fmt.num(DATA.wallet.points)}</div>
      <div class="acc-sub">тратятся в заведениях</div>
    </section>` : `
    <section class="wa-account wa-points locked" data-reveal>
      <div class="acc-top">
        <span class="label">Баллы</span>
        <span class="acc-badge">CITY RANK</span>
      </div>
      <p class="lk-note">${Access.explain('wallet.points')}</p>
      <button class="cc-howto" data-howto="wallet.points">Как получить →</button>
    </section>`}

    ${canEarn ? `
    <section class="wa-account wa-earn" data-reveal>
      <div class="acc-top">
        <span class="label">Заработок</span>
        <span class="acc-badge">AMBASSADOR</span>
      </div>
      <div class="acc-value num">${fmt.money(DATA.wallet.earnings.accrued)}</div>
      <div class="acc-sub">начислено за всё время</div>
      <div class="earn-rows">
        <div><span>В ожидании</span><b class="num">${fmt.money(DATA.wallet.earnings.pending)}</b></div>
        <div><span>Выплачено</span><b class="num">${fmt.money(DATA.wallet.earnings.paid)}</b></div>
      </div>
      <div class="acc-flag">выводится на карту · не переводится в баллы</div>
    </section>` : `
    <section class="wa-account wa-earn locked" data-reveal>
      <div class="acc-top">
        <span class="label">Заработок</span>
        <span class="acc-badge">AMBASSADOR</span>
      </div>
      <p class="lk-note">${Access.explain('wallet.earnings')}</p>
      <button class="cc-howto" data-howto="wallet.earnings">Как получить →</button>
    </section>`}

    <div class="wa-legend" data-reveal>
      <div class="label">Правило клуба</div>
      <p>Счета не складываются и не конвертируются. XP — репутация,
      баллы — клиентские награды, заработок — партнёрские начисления.</p>
    </div>
  </div>`;
}

/* ─── УСЛОВНЫЙ РАЗДЕЛ 1: MEMBER ─── */
function screenMember() {
  const open = Access.check('member').ok;

  if (!open) {
    return `<div class="cc-screen">
      ${CM.head('MEMBER', 'Member Club')}
      ${CM.locked('member', 'Member Club',
        'Клубный слой участника: приоритет брони, закрытые события, гостевые пропуска.')}
      ${memberPreview()}
    </div>`;
  }

  return `<div class="cc-screen">
    ${CM.head('MEMBER', 'Member Club')}

    <div class="mb-status" data-reveal>
      <div class="mb-row"><span class="label">основание доступа</span>
        <b>${memberReason()}</b></div>
    </div>

    <div class="mb-list">
      ${DATA.memberClub.map((item) => {
        const locked = item.need ? !Access.check(item.need).ok : false;
        return `<div class="mb-item${locked ? ' locked' : ''}" data-reveal>
          <span class="mb-axis label">${item.axis}</span>
          <span class="mb-title">${item.title}</span>
          <span class="mb-state">${locked ? 'закрыто' : 'активно'}</span>
        </div>`;
      }).join('')}
    </div>

    <div class="mb-legend" data-reveal>
      <div class="label">Почему так</div>
      <p>Одни вещи даёт ранг, другие — только членство. Поэтому два человека
      с одинаковым XP могут видеть разное.</p>
    </div>
  </div>`;
}

function memberReason() {
  const byRank = Access.rankIndex(ME.rank) >= Access.rankIndex('Житель');
  const byPlan = ['basic', 'founders'].includes(ME.membership);
  const parts = [];
  if (byRank) parts.push(`ранг «${ME.rank}»`);
  if (byPlan) parts.push(`членство ${MEMBERSHIP_LABEL[ME.membership]}`);
  return parts.join(' + ') || '—';
}

function memberPreview() {
  return `<div class="gr-preview" data-reveal>
    <div class="gp-row"><span>Приоритет брони</span><b class="mask">••••</b></div>
    <div class="gp-row"><span>Закрытые события</span><b class="mask">••</b></div>
    <div class="gp-row"><span>Гостевой пропуск</span><b class="mask">•</b></div>
    <p class="gp-note">Содержимое откроется вместе с доступом.</p>
  </div>`;
}

/* ─── УСЛОВНЫЙ РАЗДЕЛ 2: AMBASSADOR ─── */
function screenGrowth() {
  if (!Access.check('growth').ok) {
    return `<div class="cc-screen">
      ${CM.head('AMBASSADOR', 'Growth Hub')}
      ${CM.locked('growth', 'Growth Hub',
        'Ссылка для приглашений, статистика привлечённых и партнёрские начисления.')}
      <div class="gr-preview" data-reveal>
        <div class="gp-row"><span>Ссылка для приглашений</span><b class="mask">••••••</b></div>
        <div class="gp-row"><span>Приглашённые</span><b class="mask">••</b></div>
        <div class="gp-row"><span>Начисления</span><b class="mask">•••• ₽</b></div>
        <p class="gp-note">Цифры появятся вместе с доступом. Чужие данные не показываем.</p>
      </div>
    </div>`;
  }

  const g = DATA.growth;
  return `<div class="cc-screen">
    ${CM.head('AMBASSADOR', 'Твоя сеть<br>в городе')}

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
      ${CM.stat('Оборот', fmt.money(g.turnover), 'принесли партнёрам')}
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
      ${DATA.events.map((e) => `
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

/* ─── УСЛОВНЫЙ РАЗДЕЛ 3: PARTNER ─── */
function screenPartnerSpace() {
  if (!Access.check('partnerSpace').ok) {
    return `<div class="cc-screen">
      ${CM.head('PARTNER', 'Workspace')}
      ${CM.locked('partnerSpace', 'Workspace',
        'Кабинет заведения: подтверждение покупок, оборот, клиенты, программа лояльности.')}
      <div class="gr-preview" data-reveal>
        <div class="gp-row"><span>Оборот за месяц</span><b class="mask">••••• ₽</b></div>
        <div class="gp-row"><span>Подтверждений</span><b class="mask">••</b></div>
        <div class="gp-row"><span>Клиентов</span><b class="mask">••</b></div>
        <p class="gp-note">Коммерческая статистика видна только партнёру.</p>
      </div>
    </div>`;
  }
  return `<div class="cc-screen">
    ${CM.head('PARTNER', 'Workspace')}
    <div class="gr-preview" data-reveal>
      <div class="gp-row"><span>Оборот за месяц</span><b class="num">284 500 ₽</b></div>
      <div class="gp-row"><span>Подтверждений</span><b class="num">63</b></div>
      <div class="gp-row"><span>Клиентов</span><b class="num">41</b></div>
      <p class="gp-note">Демонстрация: здесь будет живая статистика заведения.</p>
    </div>
  </div>`;
}

/* ─── ПРИВИЛЕГИИ ─── */
function screenPerks() {
  const founders = Access.check('perks.founders').ok;
  return `
  <div class="cc-screen">
    ${CM.head('Привилегии', 'Что даёт<br>паспорт')}

    ${founders ? '' : `<div class="cc-locked-band" data-reveal>
      <span class="tag">Founders</span>
      <span class="txt">${Access.explain('perks.founders')}</span>
    </div>`}

    <div class="pk-list">
      ${DATA.perks.map((p) => {
        const locked = p.need ? !Access.check(p.need).ok : false;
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

/* ─── СХЕМА ДОСТУПА: делает концепт видимым ─── */
function screenMatrix() {
  const sections = [
    ['passport', 'Паспорт', 'всем'],
    ['partners', 'Партнёры', 'всем'],
    ['perks', 'Привилегии', 'всем'],
    ['wallet.points', 'Баллы', 'ранг «Житель»'],
    ['member', 'Member Club', 'ранг «Житель» или членство'],
    ['perks.founders', 'Founders-зона', 'членство Founders'],
    ['growth', 'Growth Hub', 'роль Ambassador'],
    ['partnerSpace', 'Workspace', 'роль Partner'],
  ];

  const people = Object.values(DEMO_PEOPLE);

  return `<div class="cc-screen">
    ${CM.head('Доступ', 'Три оси,<br>а не один уровень')}

    <div class="mx-intro" data-reveal>
      <p>Ранг, членство и роль считаются отдельно. Раздел открывается, когда
      выполнены его условия — и человек видит, чего не хватает.</p>
    </div>

    <div class="mx-legend" data-reveal>
      <span class="mx-lg"><i class="dot on"></i>открыто</span>
      <span class="mx-lg"><i class="dot"></i>закрыто</span>
    </div>

    <div class="mx-table" data-reveal>
      <div class="mx-thead">
        <span class="mx-sec-h">Раздел</span>
        <span class="mx-people">
          ${people.map((p) => `<span class="mx-p">${p.chip.slice(0, 4)}</span>`).join('')}
        </span>
      </div>
      ${sections.map(([id, name, cond]) => `
        <div class="mx-row">
          <span class="mx-sec">
            <b>${name}</b>
            <i>${cond}</i>
          </span>
          <span class="mx-people">
            ${people.map((p) => `<span class="mx-p"><i class="dot${Access.check(id, p).ok ? ' on' : ''}"></i></span>`).join('')}
          </span>
        </div>`).join('')}
    </div>

    <div class="mx-note" data-reveal>
      <div class="label">Читается так</div>
      <p>«Новый» не видит баллов — у него мало XP. «Basic» видит Member Club,
      хотя ранг низкий: сработало второе условие. «Амбассадор» получает Growth
      и заработок независимо от членства. «Партнёр» — свой кабинет.</p>
    </div>
  </div>`;
}

/* ══════════════════ РЕНДЕР ══════════════════ */

const SCREENS = {
  home: screenHome,
  passport: screenPassport,
  partners: screenPartners,
  wallet: screenWallet,
  member: screenMember,
  growth: screenGrowth,
  partnerSpace: screenPartnerSpace,
  perks: screenPerks,
  matrix: screenMatrix,
};

function render(screen) {
  return (SCREENS[screen] || SCREENS.home)();
}

/* ══════════════════ СОБЫТИЯ ══════════════════ */

function bind(root) {
  $$('[data-go]', root).forEach((n) =>
    n.addEventListener('click', (e) => {
      e.stopPropagation();
      App.go(n.dataset.go);
    }));

  $$('[data-back]', root).forEach((n) =>
    n.addEventListener('click', (e) => {
      e.stopPropagation();
      App.back();
    }));

  $$('[data-person]', root).forEach((n) =>
    n.addEventListener('click', (e) => {
      e.stopPropagation();
      App.switchPerson(n.dataset.person);
    }));

  $$('[data-copy]', root).forEach((n) =>
    n.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(n.dataset.copy);
        toast('Ссылка скопирована');
      } catch (_) {
        toast('Не удалось скопировать', 'warn');
      }
    }));

  $$('[data-howto]', root).forEach((n) =>
    n.addEventListener('click', () => {
      toast(Access.explain(n.dataset.howto), 'warn');
    }));

  $$('[data-partner]', root).forEach((n) =>
    n.addEventListener('click', () => openPartner(n.dataset.partner)));

  const qrBtn = $('#psQrBtn', root);
  if (qrBtn) {
    qrBtn.addEventListener('click', () => {
      const qr = $('#psQr', root);
      const hidden = qr.hasAttribute('hidden');
      if (hidden) qr.removeAttribute('hidden');
      else qr.setAttribute('hidden', '');
      qrBtn.querySelector('span').textContent = hidden ? 'Скрыть QR' : 'Показать QR';
      haptic('light');
    });
  }
}

function openPartner(id) {
  const p = DATA.partners.find((x) => x.id === id);
  if (!p) return;
  const host = $('#sheet');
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

/* ══════════════════ СТАРТ ══════════════════ */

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

  App.start('#app');
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init);
} else {
  init();
}

/* Демо-стенд: доступ к внутренним объектам для проверок.
   В продакшене этот блок удаляется — наружу ничего не отдаётся. */
if (typeof window !== 'undefined') {
  window.CC_DEBUG = { DEMO_PEOPLE, RANKS, RULES, Access, App, ME: () => ME, DATA };
}
