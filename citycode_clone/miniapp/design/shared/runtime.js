/* CITY CODE 2.0 — прототип. Общий рантайм для трёх концепций.
   Данные демонстрационные: backend ещё не подключён (этап C/D). */

const CC = {
  user: {
    name: 'Вероника Д.',
    passport: 'CC-069921',
    xp: 1240,
    rank: 'Исследователь',
    rankIndex: 3,
    nextRank: { name: 'Проводник', need: 2000 },
    membership: 'founders',        // none | basic | founders
    membershipUntil: '2027-03-14',
    role: 'member',                // member | ambassador | partner | admin
    bloggerCode: 'ccdb08fd',
    invited: 24, buyers: 11,
  },
  wallet: {
    xp: 1240,
    points: 830,
    earnings: 4200,
    pending: 850,
    paid: 2100,
  },
  partners: [
    { id: 'PT-a91f', name: 'Кофейня «Арка»', cat: 'Кофе', dist: 420, budget: 10,
      reward: 'Баллы после покупки', perks: 'Скидка 10% по паспорту', status: 'active',
      hue: 22, initial: 'А',
      story: 'Обжаривают зерно на месте, стойка у окна смотрит на бухту.' },
    { id: 'PT-b22c', name: 'Ресторан «Бухта»', cat: 'Рестораны', dist: 890, budget: 12,
      reward: 'Купон на следующую покупку', perks: 'Столик вне очереди', status: 'active',
      hue: 34, initial: 'Б', story: 'Рыба с утреннего рынка, вид на рейд.' },
    { id: 'PT-c14e', name: 'Пекарня «Соль»', cat: 'Пекарни', dist: 1150, budget: 8,
      reward: 'Подарок', perks: 'Дегустация при визите', status: 'active',
      hue: 16, initial: 'С', story: 'Хлеб на закваске, окна во двор.' },
    { id: 'PT-d77a', name: 'Винодельня «Ласпи»', cat: 'Гастрономия', dist: 12400, budget: 15,
      reward: 'Баллы после покупки', perks: 'Дегустация для Founders', status: 'active',
      hue: 356, initial: 'Л', story: 'Терруар ЮБК, маленькие партии.' },
    { id: 'PT-e33b', name: 'Сёрф-клуб «Волна»', cat: 'Активности', dist: 3200, budget: 10,
      reward: 'Скидка до оплаты', perks: 'Прокат со скидкой', status: 'active',
      hue: 198, initial: 'В', story: 'Выходят в море от Яшмового пляжа.' },
    { id: 'PT-f18d', name: 'Книжный «Порт»', cat: 'Культура', dist: 730, budget: 9,
      reward: 'Купон на следующую покупку', perks: 'Закрытые чтения', status: 'active',
      hue: 265, initial: 'П', story: 'Малый зал, лекции по средам.' },
  ],
  events: [
    { id: 1, t: '19:30', title: 'Арка · дегустация', sub: 'Кофейня «Арка»', amount: '+250 ₽', kind: 'accrual' },
    { id: 2, t: '14:02', title: 'Приглашён клиент', sub: 'по ссылке ccdb08fd', amount: '', kind: 'invite' },
    { id: 3, t: '12:15', title: '«Бухта» · ужин', sub: 'чек 3 200 ₽', amount: '+192 ₽', kind: 'accrual' },
    { id: 4, t: 'вчера', title: 'Визит подтверждён', sub: 'Пекарня «Соль»', amount: '+38', kind: 'points' },
    { id: 5, t: 'вчера', title: 'Выплата', sub: 'на карту · 2 100 ₽', amount: '−2 100 ₽', kind: 'payout' },
    { id: 6, t: '09 дек', title: 'Достигнут ранг', sub: 'Исследователь · 800 XP', amount: '', kind: 'rank' },
  ],
  access: {
    passport:      { ok: true },
    partners:      { ok: true },
    perks:         { ok: true },
    wallet:        { ok: true },
    rewards:       { ok: true },
    growth:        { ok: true },
    foundersLounge:{ ok: true },
    partnerSpace:  { ok: false, need: 'Партнёр', hint: 'Раздел для заведений CITY CODE' },
    admin:         { ok: false, need: 'Администратор', hint: 'Служебный раздел' },
  },
};

/* ── навигация: стек экранов, hash, кнопка «назад» ── */
const Nav = {
  stack: [],
  root: null,
  render: null,

  init(rootSelector, renderFn) {
    this.root = document.querySelector(rootSelector);
    this.render = renderFn;
    window.addEventListener('popstate', () => {
      if (this.stack.length > 1) this.stack.pop();
      this.paint();
    });
  },

  go(screen, opts = {}) {
    if (this.stack[this.stack.length - 1] === screen && !opts.force) return;
    this.stack.push(screen);
    this.paint();
    if (opts.haptic !== false) haptic('light');
  },

  replace(screen) {
    this.stack[this.stack.length - 1] = screen;
    this.paint();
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
    this.root.innerHTML = this.render(screen);
    this.root.querySelectorAll('[data-go]').forEach(el => {
      el.addEventListener('click', e => {
        e.stopPropagation();
        this.go(el.dataset.go);
      });
    });
    this.root.querySelectorAll('[data-back]').forEach(el => {
      el.addEventListener('click', e => {
        e.stopPropagation();
        this.back();
      });
    });
    if (this.afterRender) this.afterRender(screen);
  },
};

/* ── тактильная отдача и уважение к prefers-reduced-motion ── */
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

function reduceMotion() {
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

/* ── счётчик: анимированное число ── */
function animateNumber(el, to, opts = {}) {
  const from = Number(el.dataset.value || 0);
  el.dataset.value = to;
  const dur = opts.duration || 620;
  const fmt = opts.format || (n => Math.round(n).toLocaleString('ru-RU'));
  if (reduceMotion() || dur === 0) { el.textContent = fmt(to); return; }
  const t0 = performance.now();
  const ease = t => 1 - Math.pow(1 - t, 3);
  function frame(now) {
    const p = Math.min(1, (now - t0) / dur);
    el.textContent = fmt(from + (to - from) * ease(p));
    if (p < 1) requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);
}

/* ── прогресс-полоса: заполнение по data-value ── */
function fillBars(scope) {
  (scope || document).querySelectorAll('[data-fill]').forEach(el => {
    const pct = Math.max(0, Math.min(100, Number(el.dataset.fill)));
    if (reduceMotion()) { el.style.width = pct + '%'; return; }
    requestAnimationFrame(() => {
      el.style.width = '0%';
      requestAnimationFrame(() => { el.style.width = pct + '%'; });
    });
  });
}

/* ── поочерёдное появление ── */
function stagger(scope, sel = '[data-stagger]') {
  const items = (scope || document).querySelectorAll(sel);
  items.forEach((el, i) => {
    el.style.setProperty('--i', i);
    el.classList.add('in');
  });
}

/* Страховка: если анимация по какой-то причине не запустилась,
   содержимое всё равно обязано быть видимым. Невидимый экран — это баг,
   а не «красивое появление». */
function revealAll(scope) {
  (scope || document).querySelectorAll('[data-stagger]:not(.in)')
    .forEach(el => el.classList.add('in'));
}
setTimeout(() => revealAll(document), 900);

/* ── тосты ── */
function toast(message, kind = 'ok') {
  let host = document.querySelector('.cc-toast-host');
  if (!host) {
    host = document.createElement('div');
    host.className = 'cc-toast-host';
    document.body.appendChild(host);
  }
  const el = document.createElement('div');
  el.className = 'cc-toast ' + kind;
  el.textContent = message;
  host.appendChild(el);
  requestAnimationFrame(() => el.classList.add('show'));
  setTimeout(() => {
    el.classList.remove('show');
    setTimeout(() => el.remove(), 260);
  }, 2200);
  haptic(kind === 'ok' ? 'success' : 'warn');
}

/* ── выдвижная панель ── */
function sheet(host, html) {
  host.innerHTML = `<div class="cc-sheet-veil"></div><div class="cc-sheet">${html}</div>`;
  host.setAttribute('aria-hidden', 'false');
  requestAnimationFrame(() => host.classList.add('open'));
  host.querySelector('.cc-sheet-veil').addEventListener('click', () => closeSheet(host));
}

function closeSheet(host) {
  host.classList.remove('open');
  setTimeout(() => {
    host.innerHTML = '';
    host.setAttribute('aria-hidden', 'true');
  }, 240);
}

/* ── Telegram WebApp: safe areas, тема, высота ── */
function initTelegram() {
  const tg = window.Telegram?.WebApp;
  if (!tg) {
    document.documentElement.style.setProperty('--safe-top', '12px');
    document.documentElement.style.setProperty('--safe-bottom', '12px');
    return;
  }
  try {
    tg.ready();
    tg.expand();
    const apply = () => {
      const vt = tg.viewportStableHeight || window.innerHeight;
      document.documentElement.style.setProperty('--vh', vt + 'px');
      document.documentElement.style.setProperty('--safe-top', (tg.contentSafeAreaInset?.top ?? tg.safeAreaInset?.top ?? 0) + 'px');
      document.documentElement.style.setProperty('--safe-bottom', (tg.contentSafeAreaInset?.bottom ?? tg.safeAreaInset?.bottom ?? 0) + 'px');
    };
    apply();
    tg.onEvent('viewportChanged', apply);
  } catch (_) {}
}

initTelegram();
