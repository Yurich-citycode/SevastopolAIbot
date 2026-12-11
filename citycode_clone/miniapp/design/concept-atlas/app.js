/* ATLAS — навигационная графика, чертёж, архитектурная сетка.
   Идея: CITY CODE как атлас города. Карта — навигация, паспорт — карточка объекта. */

const A = { opened: false };

/* ─────────── Главная: карта-атлас ─────────── */
function atlasHome() {
  const u = CC.user;
  return `
  <div class="a-home">
    <header class="a-head" data-stagger>
      <div class="a-mark">
        <svg viewBox="0 0 32 32" aria-hidden="true">
          <path d="M3 3h10v10H3zM19 3h10v10H19zM3 19h10v10H3z" fill="none" stroke="currentColor" stroke-width="1.2"/>
          <path d="M19 19h10v10H19z" stroke="var(--accent)" stroke-width="1.2" fill="var(--accent)"/>
        </svg>
        <span>CITY CODE</span>
      </div>
      <div class="a-coord">44°36′N<br>33°31′E</div>
    </header>

    <div class="a-title" data-stagger>
      <span class="a-eyebrow">Севастополь · ${u.rank}</span>
      <h1>${u.name.split(' ')[0]},<br><em>твой город</em><br>открыт.</h1>
    </div>

    <nav class="a-map" data-stagger>
      ${atlasMapNode('passport', 'Паспорт', '01', `${u.xp} XP`, 'span-2')}
      ${atlasMapNode('partners', 'Партнёры', '02', '6 точек')}
      ${atlasMapNode('wallet', 'Wallet', '03', '830 баллов')}
      ${atlasMapNode('growth', 'Growth', '04', '24 приглашено', 'span-2')}
      ${atlasMapNode('perks', 'Привилегии', '05', 'Founders')}
      ${atlasMapNode('partnerSpace', 'Workspace', '06', 'для заведений', '', true)}
    </nav>

    <div class="a-strip" data-stagger>
      <div><b>${u.invited}</b><span>приглашено</span></div>
      <div><b>${u.buyers}</b><span>покупали</span></div>
      <div><b>4 200 ₽</b><span>начислено</span></div>
    </div>
  </div>`;
}

function atlasMapNode(screen, label, num, meta, cls = '', locked = false) {
  const acc = CC.access[screen];
  const isLocked = locked || (acc && !acc.ok);
  return `
  <button class="a-node ${cls} ${isLocked ? 'locked' : ''}" data-go="${screen}">
    <span class="a-node-num">${num}</span>
    <span class="a-node-label">${label}${isLocked ? '<i class="a-lock">— закрыт</i>' : ''}</span>
    <span class="a-node-meta">${meta}</span>
    <span class="a-node-tick"></span>
  </button>`;
}

/* ─────────── Digital Passport: раскрывающаяся карта ─────────── */
function atlasPassport() {
  const u = CC.user;
  const pct = Math.round(u.xp / u.nextRank.need * 100);
  return `
  <div class="a-passport">
    <button class="a-back" data-back>← <span>назад</span></button>

    <div class="a-card ${A.opened ? 'opened' : ''}" id="aCard">
      <div class="a-card-face">
        <div class="a-card-top">
          <span class="a-coord">PASSPORT / ${u.passport}</span>
          <span class="a-badge">${u.membership === 'founders' ? 'FOUNDERS' : 'BASIC'}</span>
        </div>

        <div class="a-card-name">${u.name}</div>
        <div class="a-card-rank">${u.rank}</div>

        <div class="a-card-bottom">
          <div class="a-figure">
            <b data-jack>${u.xp}</b>
            <span>XP</span>
          </div>
          <div class="a-qr" aria-label="QR паспорта">
            ${atlasQR()}
          </div>
        </div>

        <div class="a-card-progress">
          <div class="cc-bar"><i data-fill="${pct}"></i></div>
          <div class="a-card-progress-cap">
            <span>${u.rank}</span>
            <span>${u.nextRank.need - u.xp} до «${u.nextRank.name}»</span>
          </div>
        </div>
      </div>

      <div class="a-card-reveal">
        <h3>Что это даёт</h3>
        <ul>
          <li><span>Скидки у партнёров</span><b>6</b></li>
          <li><span>Баллов накоплено</span><b>830</b></li>
          <li><span>Действует до</span><b>14.03.27</b></li>
        </ul>
        <button class="a-cta" data-go="partners">Смотреть партнёров →</button>
      </div>
    </div>

    <p class="a-hint" id="aHint">Нажми на карту — раскроется детали</p>

    <div class="a-ledger" data-stagger>
      <h3>Три баланса</h3>
      ${['XP — городская активность|1 240|не деньги',
         'Баллы — от партнёров|830|внутренние',
         'Заработок — амбассадора|4 200 ₽|выплаты вручную'].map((row, i) => {
        const [a, b, c] = row.split('|');
        return `<div class="a-ledger-row"><span class="n">0${i + 1}</span>
          <span class="t">${a}</span><b>${b}</b><small>${c}</small></div>`;
      }).join('')}
    </div>
  </div>`;
}

function atlasQR() {
  let seed = 7;
  const cells = [];
  for (let y = 0; y < 7; y++) {
    for (let x = 0; x < 7; x++) {
      seed = (seed * 1103515245 + 12345) & 0x7fffffff;
      const on = ((seed >> 16) & 1) || (x < 2 && y < 2) || (x > 4 && y < 2) || (x < 2 && y > 4);
      if (on) cells.push(`<rect x="${x}" y="${y}" width="1" height="1"/>`);
    }
  }
  return `<svg viewBox="0 0 7 7" shape-rendering="crispEdges">${cells.join('')}</svg>`;
}

/* ─────────── Partner Circle: пространственная навигация ─────────── */
function atlasPartners() {
  return `
  <div class="a-partners">
    <button class="a-back" data-back>← <span>назад</span></button>
    <div class="a-title small" data-stagger>
      <span class="a-eyebrow">Partner Circle · 6 активных</span>
      <h1>Кто в клубе</h1>
    </div>

    <div class="a-filters" data-stagger>
      ${['Все', 'Кофе', 'Еда', 'Культура', 'Море'].map((f, i) =>
        `<button class="a-chip ${i === 0 ? 'on' : ''}">${f}</button>`).join('')}
    </div>

    <div class="a-ring" data-stagger>
      ${CC.partners.map((p, i) => {
        const ang = (i / CC.partners.length) * Math.PI * 2 - Math.PI / 2;
        const r = 116;
        const x = 50 + Math.cos(ang) * 34;
        const y = 50 + Math.sin(ang) * 34;
        return `<button class="a-dot" style="left:${x}%;top:${y}%;--d:${i}"
                  data-open="${p.id}" title="${p.name}">
          <span class="a-dot-in" style="--h:${p.hue}">${p.initial}</span>
          <span class="a-dot-dist">${(p.dist / 1000).toFixed(1)}км</span>
        </button>`;
      }).join('')}
      <div class="a-ring-center">
        <b>6</b><span>партнёров</span>
      </div>
    </div>

    <button class="a-list-link" data-go="partnersList">Списком ↓</button>
  </div>`;
}

function atlasPartnersList() {
  return `
  <div class="a-partners">
    <button class="a-back" data-back>← <span>назад</span></button>
    <div class="a-title small"><h1>Партнёры</h1></div>
    <div class="a-list">
      ${CC.partners.map(p => `
        <button class="a-row" data-open="${p.id}">
          <span class="a-row-mark" style="--h:${p.hue}">${p.initial}</span>
          <span class="a-row-body">
            <b>${p.name}</b>
            <small>${p.cat} · ${(p.dist / 1000).toFixed(1)} км · ${p.budget}%</small>
          </span>
          <span class="a-row-arrow">→</span>
        </button>`).join('')}
    </div>
  </div>`;
}

/* ─────────── Wallet: три независимых счёта ─────────── */
function atlasWallet() {
  const w = CC.wallet;
  return `
  <div class="a-wallet">
    <button class="a-back" data-back>← <span>назад</span></button>
    <div class="a-title small" data-stagger>
      <span class="a-eyebrow">City Wallet</span>
      <h1>Три счёта.<br>Не смешиваются.</h1>
    </div>

    <div class="a-accounts">
      ${aAccount('01', 'XP', w.xp, 'за действия в городе', 'Не деньги. На ранг.', 'xp', 100)}
      ${aAccount('02', 'Баллы', w.points, 'от партнёров', 'Тратятся у них же', 'points', 62)}
      ${aAccount('03', 'Заработок', w.earnings, 'как амбассадор', 'Выплаты вручную', 'rub', 44)}
    </div>

    <div class="a-note" data-stagger>
      <b>Почему раздельно.</b>
      XP нельзя обменять на рубли. Баллы не выводятся. Заработок — единственный
      рублёвый счёт, и выплачивает его человек, а не бот.
    </div>
  </div>`;
}

function aAccount(num, title, value, sub, foot, kind, pct) {
  const fmt = kind === 'rub'
    ? `<span data-num="${value}">${value.toLocaleString('ru-RU')}</span> ₽`
    : `<span data-num="${value}">${value.toLocaleString('ru-RU')}</span>`;
  return `
  <div class="a-account" data-stagger data-kind="${kind}">
    <div class="a-acc-top"><span>${num}</span><span>${sub}</span></div>
    <div class="a-acc-value">${fmt}</div>
    <div class="a-acc-bar"><div class="cc-bar"><i data-fill="${pct}"></i></div></div>
    <div class="a-acc-foot">${title} · ${foot}</div>
  </div>`;
}

/* ─────────── Growth Hub: таймлайн ─────────── */
function atlasGrowth() {
  return `
  <div class="a-growth">
    <button class="a-back" data-back>← <span>назад</span></button>
    <div class="a-title small" data-stagger>
      <span class="a-eyebrow">Growth Hub · амбассадор</span>
      <h1>24 приглашено<br><em>11 купили</em></h1>
    </div>

    <div class="a-link-box" data-stagger>
      <span class="a-link-label">твоя ссылка</span>
      <code>t.me/SevastopolAIBot?start=${CC.user.bloggerCode}</code>
      <button class="a-copy" data-copy="ccdb08fd">копировать</button>
    </div>

    <div class="a-timeline">
      ${CC.events.map((e, i) => `
        <div class="a-ev" data-stagger data-kind="${e.kind}">
          <span class="a-ev-t">${e.t}</span>
          <span class="a-ev-line"><i></i></span>
          <span class="a-ev-body">
            <b>${e.title}</b>
            <small>${e.sub}</small>
          </span>
          ${e.amount ? `<span class="a-ev-amt">${e.amount}</span>` : ''}
        </div>`).join('')}
    </div>

    <div class="a-payout" data-stagger>
      <div><span>доступно к выплате</span><b>4 200 ₽</b></div>
      <div><span>в ожидании</span><b>850 ₽</b></div>
    </div>
  </div>`;
}

/* ─────────── Привилегии ─────────── */
function atlasPerks() {
  const perks = [
    ['Скидка 10%', 'Кофейня «Арка»', true],
    ['Столик вне очереди', 'Ресторан «Бухта»', true],
    ['Дегустация', 'Винодельня «Ласпи»', true, 'Founders'],
    ['Закрытые чтения', 'Книжный «Порт»', true],
    ['Гостевой пропуск +1', 'CITY CODE', false, 'Founders'],
  ];
  return `
  <div class="a-perks">
    <button class="a-back" data-back>← <span>назад</span></button>
    <div class="a-title small"><h1>Привилегии</h1>
      <span class="a-eyebrow">по паспорту ${CC.user.passport}</span></div>
    <div class="a-perk-grid">
      ${perks.map(([t, who, ok, lock]) => `
        <div class="a-perk ${ok ? '' : 'locked'}" data-stagger>
          <span class="a-perk-t">${t}</span>
          <span class="a-perk-w">${who}</span>
          ${lock ? `<span class="a-perk-lock">${lock} Access</span>` : ''}
          ${ok ? '<span class="a-perk-on">активно</span>' : '<span class="a-perk-off">недоступно</span>'}
        </div>`).join('')}
    </div>
  </div>`;
}

/* ─────────── Заглушка доступа ─────────── */
function atlasLocked() {
  return `
  <div class="a-locked-screen">
    <button class="a-back" data-back>← <span>назад</span></button>
    <div class="a-lock-figure">${atlasQR()}</div>
    <h1>Этот раздел<br>для заведений</h1>
    <p>Partner Workspace открывается после подключения заведения к CITY CODE.
       Внутри — подтверждение покупок, статистика и управление программой.</p>
    <button class="a-cta" data-go="partners">Посмотреть партнёров →</button>
  </div>`;
}

/* ─────────── рендер ─────────── */
const ATLAS_SCREENS = {
  home: atlasHome,
  passport: atlasPassport,
  partners: atlasPartners,
  partnersList: atlasPartnersList,
  wallet: atlasWallet,
  growth: atlasGrowth,
  perks: atlasPerks,
  partnerSpace: atlasLocked,
};

function atlasRender(screen) {
  const fn = ATLAS_SCREENS[screen] || atlasHome;
  return `<div class="cc-screen enter" data-screen="${screen}">${fn()}</div>`;
}

Nav.init('#app', atlasRender);
Nav.stack = ['home'];
/* Сначала обработчик, потом первый рендер: иначе послеRender
   не успевает подписаться и экран остаётся прозрачным. */

Nav.afterRender = (screen) => {
  fillBars(document);
  stagger(document);
  document.querySelectorAll('[data-copy]').forEach(b => {
    b.addEventListener('click', () => {
      navigator.clipboard?.writeText('https://t.me/SevastopolAIBot?start=' + b.dataset.copy);
      toast('Ссылка скопирована');
    });
  });
  document.querySelectorAll('[data-open]').forEach(b => {
    b.addEventListener('click', () => openPartner(b.dataset.open));
  });
  const card = document.getElementById('aCard');
  if (card) {
    card.addEventListener('click', () => {
      A.opened = !A.opened;
      card.classList.toggle('opened', A.opened);
      haptic('light');
      const hint = document.getElementById('aHint');
      if (hint) hint.textContent = A.opened ? 'Нажми ещё раз — свернётся' : 'Нажми на карту — раскроется детали';
    });
  }
};

/* ─────────── панель партнёра ─────────── */
function openPartner(id) {
  const p = CC.partners.find(x => x.id === id);
  if (!p) return;
  sheet(document.getElementById('sheet'), `
    <div class="a-sheet-in">
      <div class="a-sheet-mark" style="--h:${p.hue}">${p.initial}</div>
      <h2>${p.name}</h2>
      <div class="a-sheet-meta">${p.cat} · ${(p.dist / 1000).toFixed(1)} км</div>
      <p class="a-sheet-story">${p.story}</p>
      <div class="a-sheet-rows">
        <div><span>Бюджет программы</span><b>${p.budget}%</b></div>
        <div><span>Вознаграждение</span><b>${p.reward}</b></div>
        <div><span>Привилегия</span><b>${p.perks}</b></div>
      </div>
      <button class="a-cta" onclick="toast('Визит отмечен — проверят у стойки','ok')">
        Подтвердить визит →
      </button>
      <button class="a-cta ghost" data-close-sheet>Закрыть</button>
    </div>
  `);
  document.querySelector('[data-close-sheet]').addEventListener('click',
    () => closeSheet(document.getElementById('sheet')));
}

/* Первый рендер — только после того, как назначен afterRender.
   Иначе stagger не срабатывает и экран остаётся прозрачным. */
Nav.paint();
