/* LEDGER — редакционная концепция.
   Идея: CITY CODE как независимый городской журнал о членстве.
   Крупная типографика, асимметричная сетка, номер выпуска, поля как в печати. */

const L = { issue: '04', opened: false };

function ledgerHeader(screen) {
  return `
  <header class="l-head">
    <span class="l-issue">CITY CODE · ВЫПУСК ${L.issue}</span>
    <span class="l-date">${new Date().toLocaleDateString('ru-RU', { day: '2-digit', month: 'long' })}</span>
  </header>`;
}

/* ─────────── Главная: обложка журнала ─────────── */
function ledgerHome() {
  const u = CC.user;
  return `
  <div class="l-home">
    ${ledgerHeader()}

    <div class="l-cover" data-stagger>
      <div class="l-cover-kicker">Севастополь · клубный номер</div>
      <h1 class="l-cover-title">
        Двадцать<br>четыре<br><span class="l-em">человека,</span><br>которых<br>привёл ты.
      </h1>
      <div class="l-cover-rule"></div>
      <p class="l-lede">
        Город открывается не по кнопке. Он открывается людям, которых ты позвал,
        и местам, которые их запомнили.
      </p>
    </div>

    <div class="l-cover-meta" data-stagger>
      <div class="l-meta-item">
        <span class="l-meta-label">Ранг</span>
        <span class="l-meta-value">${u.rank}</span>
      </div>
      <div class="l-meta-item">
        <span class="l-meta-label">XP</span>
        <span class="l-meta-value">${u.xp.toLocaleString('ru-RU')}</span>
      </div>
      <div class="l-meta-item">
        <span class="l-meta-label">Членство</span>
        <span class="l-meta-value">Founders</span>
      </div>
    </div>

    <nav class="l-contents" data-stagger>
      <div class="l-contents-head">
        <span>Содержание</span>
        <span>${CC.partners.length} партнёров</span>
      </div>
      ${[
        ['passport', 'Паспорт', 'кто ты в этом городе', 'стр. 02'],
        ['partners', 'Партнёры', 'где тебя узнают', 'стр. 06'],
        ['wallet', 'Wallet', 'три независимых счёта', 'стр. 14'],
        ['growth', 'Growth', 'кого ты привёл', 'стр. 18'],
        ['perks', 'Привилегии', 'что открыто сейчас', 'стр. 22'],
      ].map(([go, title, sub, page]) => `
        <button class="l-toc" data-go="${go}">
          <span class="l-toc-page">${page}</span>
          <span class="l-toc-body">
            <span class="l-toc-title">${title}</span>
            <span class="l-toc-sub">${sub}</span>
          </span>
          <span class="l-toc-arrow">→</span>
        </button>`).join('')}
    </nav>

    <div class="l-colophon" data-stagger>
      <span>Членство действует до 14 марта 2027</span>
      <span>Паспорт ${u.passport}</span>
    </div>
  </div>`;
}

/* ─────────── Digital Passport: редакционный разворот ─────────── */
function ledgerPassport() {
  const u = CC.user;
  const pct = Math.round(u.xp / u.nextRank.need * 100);
  return `
  <div class="l-page">
    <button class="l-back" data-back>← Содержание</button>
    ${ledgerHeader()}

    <div class="l-chapter">
      <span class="l-chapter-num">02</span>
      <span class="l-chapter-label">Паспорт</span>
    </div>

    <h1 class="l-h1">Не карта.<br><span class="l-em">Удостоверение</span><br>горожанина.</h1>

    <div class="l-passport" id="lPassport">
      <div class="l-pp-top">
        <span class="l-pp-id">${u.passport}</span>
        <span class="l-pp-badge">FOUNDERS</span>
      </div>

      <div class="l-pp-name">${u.name}</div>

      <div class="l-pp-grid">
        <div class="l-pp-cell">
          <span class="l-pp-k">Ранг</span>
          <span class="l-pp-v">${u.rank}</span>
        </div>
        <div class="l-pp-cell">
          <span class="l-pp-k">XP</span>
          <span class="l-pp-v num" data-num="${u.xp}">${u.xp}</span>
        </div>
        <div class="l-pp-cell">
          <span class="l-pp-k">Действует до</span>
          <span class="l-pp-v">14.03.2027</span>
        </div>
      </div>

      <div class="l-pp-bottom">
        <div class="l-pp-progress">
          <div class="l-pp-progress-cap">
            <span>до «${u.nextRank.name}»</span>
            <span>${u.nextRank.need - u.xp} XP</span>
          </div>
          <div class="cc-bar"><i data-fill="${pct}"></i></div>
        </div>
        <div class="l-pp-qr">${ledgerQR()}</div>
      </div>

      <div class="l-pp-fold">
        <div class="l-fold-line"></div>
        <div class="l-fold-body">
          <p><b>Привилегия Founders.</b> Гостевой пропуск +1 в партнёрские заведения,
             ранний доступ к афише и закрытые ужины раз в сезон.</p>
          <button class="l-link" data-go="perks">Все привилегии →</button>
        </div>
      </div>
    </div>

    <p class="l-figcap">Фиг. 1 — паспорт как основной объект. Нажми, чтобы развернуть.</p>

    <div class="l-pullquote" data-stagger>
      «XP — это про город. Баллы — про партнёров. Заработок — про тебя.
      Смешивать их — значит потерять все три.»
    </div>
  </div>`;
}

function ledgerQR() {
  let seed = 19;
  const cells = [];
  for (let y = 0; y < 9; y++) {
    for (let x = 0; x < 9; x++) {
      seed = (seed * 1103515245 + 12345) & 0x7fffffff;
      const corner = (x < 2 && y < 2) || (x > 6 && y < 2) || (x < 2 && y > 6);
      const on = corner || ((seed >> 17) & 1);
      if (on) cells.push(`<rect x="${x}" y="${y}" width="1" height="1"/>`);
    }
  }
  return `<svg viewBox="0 0 9 9" shape-rendering="crispEdges">${cells.join('')}</svg>`;
}

/* ─────────── Partner Circle: журнальная подборка ─────────── */
function ledgerPartners() {
  const feat = CC.partners[0];
  const rest = CC.partners.slice(1);
  return `
  <div class="l-page">
    <button class="l-back" data-back>← Содержание</button>
    ${ledgerHeader()}

    <div class="l-chapter">
      <span class="l-chapter-num">06</span>
      <span class="l-chapter-label">Партнёры</span>
    </div>

    <h1 class="l-h1">Шесть мест,<br>где тебя<br><span class="l-em">узнают.</span></h1>

    <div class="l-filters">
      ${['Все', 'Кофе', 'Еда', 'Культура', 'Море'].map((f, i) =>
        `<button class="l-chip ${i === 0 ? 'on' : ''}">${f}</button>`).join('')}
    </div>

    <button class="l-feature" data-open="${feat.id}">
      <div class="l-feature-mark" style="--h:${feat.hue}">${feat.initial}</div>
      <div class="l-feature-body">
        <span class="l-feature-kicker">${feat.cat} · ${(feat.dist / 1000).toFixed(1)} км</span>
        <h2 class="l-feature-title">${feat.name}</h2>
        <p class="l-feature-lede">${feat.story}</p>
        <span class="l-feature-meta">бюджет ${feat.budget}% · ${feat.perks}</span>
      </div>
    </button>

    <div class="l-rubric">Остальные в клубе</div>

    <div class="l-list">
      ${rest.map((p, i) => `
        <button class="l-entry" data-open="${p.id}">
          <span class="l-entry-num">0${i + 1}</span>
          <span class="l-entry-body">
            <b>${p.name}</b>
            <small>${p.cat} · ${(p.dist / 1000).toFixed(1)} км · ${p.reward}</small>
          </span>
          <span class="l-entry-mark" style="--h:${p.hue}"></span>
        </button>`).join('')}
    </div>
  </div>`;
}

/* ─────────── Wallet: три очерка ─────────── */
function ledgerWallet() {
  const w = CC.wallet;
  return `
  <div class="l-page">
    <button class="l-back" data-back>← Содержание</button>
    ${ledgerHeader()}

    <div class="l-chapter">
      <span class="l-chapter-num">14</span>
      <span class="l-chapter-label">Wallet</span>
    </div>

    <h1 class="l-h1">Три счёта,<br>которые нельзя<br><span class="l-em">слить.</span></h1>

    <div class="l-essay">
      <div class="l-essay-head">
        <span class="l-essay-k">01 · город</span>
        <span class="l-essay-title">XP</span>
      </div>
      <div class="l-essay-value">${w.xp.toLocaleString('ru-RU')}</div>
      <p class="l-essay-body">
        Начисляется за прогулки, маршруты и события. Поднимает ранг.
        Деньгами не становится и на баланс не выводится.
      </p>
      <div class="l-essay-bar"><div class="cc-bar"><i data-fill="100"></i></div></div>
    </div>

    <div class="l-essay">
      <div class="l-essay-head">
        <span class="l-essay-k">02 · партнёры</span>
        <span class="l-essay-title">Баллы</span>
      </div>
      <div class="l-essay-value">${w.points.toLocaleString('ru-RU')}</div>
      <p class="l-essay-body">
        Дают заведения за покупки. Тратить можно только у того, кто начислил.
        Это не рубли и не выводятся на карту.
      </p>
      <div class="l-essay-bar"><div class="cc-bar"><i data-fill="62"></i></div></div>
    </div>

    <div class="l-essay accent">
      <div class="l-essay-head">
        <span class="l-essay-k">03 · амбассадор</span>
        <span class="l-essay-title">Заработок</span>
      </div>
      <div class="l-essay-value">${w.earnings.toLocaleString('ru-RU')} ₽</div>
      <p class="l-essay-body">
        Единственный рублёвый счёт. Начисляется по подтверждённым покупкам
        приглашённых. Выплату проводит человек, а не бот.
      </p>
      <div class="l-essay-foot">
        <span>в ожидании ${w.pending} ₽</span>
        <span>выплачено ${w.paid} ₽</span>
      </div>
    </div>

    <div class="l-pullquote">
      «Внутренний баланс — не деньги, пока не было выплаты.»
    </div>
  </div>`;
}

/* ─────────── Growth Hub: хроника ─────────── */
function ledgerGrowth() {
  return `
  <div class="l-page">
    <button class="l-back" data-back>← Содержание</button>
    ${ledgerHeader()}

    <div class="l-chapter">
      <span class="l-chapter-num">18</span>
      <span class="l-chapter-label">Growth Hub</span>
    </div>

    <h1 class="l-h1">Хроника<br><span class="l-em">приглашений.</span></h1>

    <div class="l-stat-row">
      <div><b>24</b><span>приглашено</span></div>
      <div><b>11</b><span>купили</span></div>
      <div><b>46%</b><span>конверсия</span></div>
    </div>

    <div class="l-invite">
      <span class="l-invite-k">Персональная ссылка</span>
      <code>t.me/SevastopolAIBot?start=${CC.user.bloggerCode}</code>
      <button class="l-link" data-copy="${CC.user.bloggerCode}">Скопировать</button>
    </div>

    <div class="l-chronicle">
      ${CC.events.map(e => `
        <article class="l-chron" data-kind="${e.kind}">
          <header class="l-chron-head">
            <time>${e.t}</time>
            <span class="l-chron-kind">${ledgerKind(e.kind)}</span>
            ${e.amount ? `<b class="l-chron-amt">${e.amount}</b>` : ''}
          </header>
          <h3>${e.title}</h3>
          <p>${e.sub}</p>
        </article>`).join('')}
    </div>
  </div>`;
}

function ledgerKind(k) {
  return { accrual: 'начисление', invite: 'приглашение', points: 'баллы',
           payout: 'выплата', rank: 'ранг' }[k] || k;
}

/* ─────────── Привилегии ─────────── */
function ledgerPerks() {
  const perks = [
    ['Скидка 10%', 'Кофейня «Арка»', 'по паспорту', true],
    ['Столик вне очереди', 'Ресторан «Бухта»', 'по паспорту', true],
    ['Дегустация', 'Винодельня «Ласпи»', 'Founders', true],
    ['Закрытые чтения', 'Книжный «Порт»', 'по паспорту', true],
    ['Гостевой пропуск +1', 'CITY CODE', 'Founders', false],
  ];
  return `
  <div class="l-page">
    <button class="l-back" data-back>← Содержание</button>
    ${ledgerHeader()}
    <div class="l-chapter">
      <span class="l-chapter-num">22</span>
      <span class="l-chapter-label">Привилегии</span>
    </div>
    <h1 class="l-h1">Что открыто<br><span class="l-em">сейчас.</span></h1>

    <div class="l-perks">
      ${perks.map(([t, who, cond, ok]) => `
        <div class="l-perk ${ok ? '' : 'locked'}">
          <div class="l-perk-head">
            <h3>${t}</h3>
            <span class="l-perk-tag">${ok ? 'активно' : cond + ' Access'}</span>
          </div>
          <p>${who}</p>
          ${ok ? '' : '<span class="l-perk-note">Откроется с членством Founders</span>'}
        </div>`).join('')}
    </div>
  </div>`;
}

function ledgerLocked() {
  return `
  <div class="l-page">
    <button class="l-back" data-back>← Содержание</button>
    ${ledgerHeader()}
    <div class="l-chapter">
      <span class="l-chapter-num">30</span>
      <span class="l-chapter-label">Partner Workspace</span>
    </div>
    <h1 class="l-h1">Раздел<br>для <span class="l-em">заведений.</span></h1>
    <p class="l-lede">
      Подтверждение покупок, статистика программы и управление своим
      присутствием в клубе. Открывается после подключения заведения.
    </p>
    <button class="l-cta" data-go="partners">Посмотреть партнёров →</button>
  </div>`;
}

/* ─────────── рендер ─────────── */
const LEDGER_SCREENS = {
  home: ledgerHome, passport: ledgerPassport, partners: ledgerPartners,
  wallet: ledgerWallet, growth: ledgerGrowth, perks: ledgerPerks,
  partnerSpace: ledgerLocked,
};

function ledgerRender(screen) {
  const fn = LEDGER_SCREENS[screen] || ledgerHome;
  return `<div class="cc-screen enter" data-screen="${screen}">${fn()}</div>`;
}

Nav.init('#app', ledgerRender);
Nav.stack = ['home'];
/* Сначала обработчик, потом первый рендер: иначе послеRender
   не успевает подписаться и экран остаётся прозрачным. */

Nav.afterRender = () => {
  fillBars(document);
  stagger(document);
  document.querySelectorAll('[data-copy]').forEach(b => {
    b.addEventListener('click', () => {
      navigator.clipboard?.writeText('https://t.me/SevastopolAIBot?start=' + b.dataset.copy);
      toast('Скопировано');
    });
  });
  document.querySelectorAll('[data-open]').forEach(b => {
    b.addEventListener('click', () => openPartnerLedger(b.dataset.open));
  });
  const pp = document.getElementById('lPassport');
  if (pp) {
    pp.addEventListener('click', () => {
      pp.classList.toggle('open');
      haptic('light');
    });
  }
};

function openPartnerLedger(id) {
  const p = CC.partners.find(x => x.id === id);
  if (!p) return;
  sheet(document.getElementById('sheet'), `
    <div class="l-sheet">
      <div class="l-sheet-head">
        <span class="l-sheet-kicker">${p.cat} · ${(p.dist / 1000).toFixed(1)} км</span>
        <span class="l-sheet-mark" style="--h:${p.hue}">${p.initial}</span>
      </div>
      <h2>${p.name}</h2>
      <p class="l-sheet-story">${p.story}</p>
      <dl class="l-sheet-dl">
        <dt>Бюджет программы</dt><dd>${p.budget}%</dd>
        <dt>Вознаграждение</dt><dd>${p.reward}</dd>
        <dt>Привилегия</dt><dd>${p.perks}</dd>
      </dl>
      <button class="l-cta" onclick="toast('Визит отмечен','ok')">Подтвердить визит →</button>
      <button class="l-link" data-close>Закрыть</button>
    </div>`);
  document.querySelector('[data-close]').addEventListener('click',
    () => closeSheet(document.getElementById('sheet')));
}

/* Первый рендер — только после того, как назначен afterRender.
   Иначе stagger не срабатывает и экран остаётся прозрачным. */
Nav.paint();
