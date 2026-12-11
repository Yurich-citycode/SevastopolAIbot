/* BEACON — концепция ночного города.
   Идея: членство как маяк. Свет = доступ, тьма = город. Оранжевый — сигнал.
   Композиция по вертикали, крупные цифры, «световые» линии вместо карточек. */

const B = { lit: false };

function beaconTop() {
  return `
  <div class="b-top">
    <span class="b-logo">
      <svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="3.2" fill="currentColor"/>
        <circle cx="12" cy="12" r="8" fill="none" stroke="currentColor" stroke-width=".7" opacity=".42"/>
        <circle cx="12" cy="12" r="11" fill="none" stroke="currentColor" stroke-width=".5" opacity=".2"/>
      </svg>
      CITY CODE
    </span>
    <span class="b-clock">${new Date().toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })}</span>
  </div>`;
}

/* ─────────── Главная ─────────── */
function beaconHome() {
  const u = CC.user;
  return `
  <div class="b-home">
    <div class="b-glow" aria-hidden="true"></div>
    ${beaconTop()}

    <div class="b-hero" data-stagger>
      <div class="b-hero-eyebrow">Севастополь · ночной клуб</div>
      <h1 class="b-hero-title">Город<br>включается<br><span class="b-accent">с тобой.</span></h1>
      <div class="b-hero-sub">${u.rank} · ${u.xp.toLocaleString('ru-RU')} XP · Founders</div>
    </div>

    <div class="b-beacon" data-stagger>
      <svg viewBox="0 0 300 120" class="b-beam" aria-hidden="true">
        <defs>
          <linearGradient id="beamG" x1="0" y1="1" x2="0" y2="0">
            <stop offset="0" stop-color="var(--accent)" stop-opacity=".38"/>
            <stop offset="1" stop-color="var(--accent)" stop-opacity="0"/>
          </linearGradient>
        </defs>
        <path d="M150 112 L86 6 Q150 -14 214 6 Z" fill="url(#beamG)"/>
        <path d="M150 112 L150 0" stroke="var(--accent)" stroke-width=".6" opacity=".5"/>
      </svg>
      <div class="b-beacon-body">
        <span class="b-beacon-num">6</span>
        <span class="b-beacon-label">партнёров в радиусе<br>3 км от тебя</span>
      </div>
    </div>

    <nav class="b-nav" data-stagger>
      ${[
        ['passport', 'Паспорт', 'CC-069921'],
        ['partners', 'Партнёры', '6 мест'],
        ['wallet', 'Wallet', '3 счёта'],
        ['growth', 'Growth', '24 чел.'],
        ['perks', 'Привилегии', 'Founders'],
        ['partnerSpace', 'Workspace', 'для заведений'],
      ].map(([go, t, m], i) => {
        const locked = CC.access[go] && !CC.access[go].ok;
        return `<button class="b-row ${locked ? 'locked' : ''}" data-go="${go}">
          <span class="b-row-i">${String(i + 1).padStart(2, '0')}</span>
          <span class="b-row-t">${t}</span>
          <span class="b-row-m">${locked ? 'закрыт' : m}</span>
          <span class="b-row-a">→</span>
        </button>`;
      }).join('')}
    </nav>

    <div class="b-foot" data-stagger>
      <span>Паспорт ${u.passport}</span>
      <span>свет · ${new Date().getFullYear()}</span>
    </div>
  </div>`;
}

/* ─────────── Passport: маяк ─────────── */
function beaconPassport() {
  const u = CC.user;
  const pct = Math.round(u.xp / u.nextRank.need * 100);
  return `
  <div class="b-page">
    <button class="b-back" data-back>← назад</button>
    ${beaconTop()}

    <div class="b-pass-title" data-stagger>
      <span class="b-kicker">Digital Passport</span>
      <h1 class="b-h1">Световой<br>паспорт</h1>
    </div>

    <div class="b-lamp ${B.lit ? 'lit' : ''}" id="bLamp">
      <div class="b-lamp-glow" aria-hidden="true"></div>
      <div class="b-lamp-core">
        <span class="b-lamp-id">${u.passport}</span>
        <span class="b-lamp-name">${u.name}</span>
        <span class="b-lamp-rank">${u.rank}</span>
        <div class="b-lamp-figure">
          <b data-num="${u.xp}">${u.xp}</b><span>XP</span>
        </div>
        <div class="b-lamp-qr">${beaconQR()}</div>
      </div>
      <div class="b-lamp-ring" aria-hidden="true"></div>
      <div class="b-lamp-ring r2" aria-hidden="true"></div>
    </div>

    <p class="b-lamp-hint" id="bLampHint">нажми — загорится QR для стойки</p>

    <div class="b-tier" data-stagger>
      <div class="b-tier-head">
        <span>${u.rank}</span>
        <span>${u.nextRank.need - u.xp} XP до «${u.nextRank.name}»</span>
      </div>
      <div class="cc-bar"><i data-fill="${pct}"></i></div>
      <div class="b-tier-marks">
        ${['Гость', 'Житель', 'Исследователь', 'Проводник', 'Амбассадор', 'Легенда'].map((r, i) => `
          <span class="${i === 2 ? 'on' : ''}${i < 2 ? 'past' : ''}">${r}</span>`).join('')}
      </div>
    </div>

    <div class="b-membership" data-stagger>
      <span class="b-mem-badge">FOUNDERS</span>
      <div>
        <b>Действует до 14 марта 2027</b>
        <small>Гостевой пропуск +1 · закрытые ужины · ранний доступ к афише</small>
      </div>
    </div>
  </div>`;
}

function beaconQR() {
  let seed = 41;
  const cells = [];
  for (let y = 0; y < 11; y++) {
    for (let x = 0; x < 11; x++) {
      seed = (seed * 1103515245 + 12345) & 0x7fffffff;
      const corner = (x < 3 && y < 3) || (x > 7 && y < 3) || (x < 3 && y > 7);
      const edge = corner && !(x === 1 && y === 1) && !(x === 9 && y === 1) && !(x === 1 && y === 9);
      const on = edge || (!corner && ((seed >> 18) & 1));
      if (on) cells.push(`<rect x="${x}" y="${y}" width="1" height="1"/>`);
    }
  }
  return `<svg viewBox="0 0 11 11" shape-rendering="crispEdges" class="b-qr-svg">${cells.join('')}</svg>`;
}

/* ─────────── Partners: карта света ─────────── */
function beaconPartners() {
  return `
  <div class="b-page">
    <button class="b-back" data-back>← назад</button>
    ${beaconTop()}

    <div class="b-pass-title" data-stagger>
      <span class="b-kicker">Partner Circle</span>
      <h1 class="b-h1">Где горит<br>твой свет</h1>
    </div>

    <div class="b-beam-map" data-stagger>
      <div class="b-map-grid" aria-hidden="true"></div>
      ${CC.partners.map((p, i) => {
        const pos = [[22, 30], [62, 22], [78, 56], [38, 68], [56, 82], [16, 56]][i];
        return `<button class="b-pin" style="left:${pos[0]}%;top:${pos[1]}%;--h:${p.hue};--d:${i}"
                  data-open="${p.id}">
          <span class="b-pin-halo"></span>
          <span class="b-pin-dot"></span>
          <span class="b-pin-name">${p.name.split(' ')[0].replace(/[«»]/g, '')}</span>
        </button>`;
      }).join('')}
      <div class="b-map-you"><span></span>ты</div>
    </div>

    <div class="b-partner-list" data-stagger>
      ${CC.partners.map(p => `
        <button class="b-pl" data-open="${p.id}">
          <span class="b-pl-bar" style="--h:${p.hue}"></span>
          <span class="b-pl-body">
            <b>${p.name}</b>
            <small>${p.cat} · ${(p.dist / 1000).toFixed(1)} км</small>
          </span>
          <span class="b-pl-b">${p.budget}%</span>
        </button>`).join('')}
    </div>
  </div>`;
}

/* ─────────── Wallet ─────────── */
function beaconWallet() {
  const w = CC.wallet;
  return `
  <div class="b-page">
    <button class="b-back" data-back>← назад</button>
    ${beaconTop()}

    <div class="b-pass-title" data-stagger>
      <span class="b-kicker">City Wallet</span>
      <h1 class="b-h1">Три<br>уровня<br>света</h1>
    </div>

    <div class="b-gauges">
      ${[
        ['XP', w.xp, 'город', 'не деньги', 100, 'city'],
        ['Баллы', w.points, 'партнёры', 'у них же тратятся', 62, 'shop'],
        ['Заработок', w.earnings, 'амбассадор', 'выплата вручную', 44, 'cash'],
      ].map(([title, value, who, note, pct, kind], i) => `
        <div class="b-gauge" data-kind="${kind}" data-stagger>
          <div class="b-gauge-ring" style="--p:${pct}">
            <svg viewBox="0 0 44 44">
              <circle cx="22" cy="22" r="19" class="bg"/>
              <circle cx="22" cy="22" r="19" class="fg"
                      style="stroke-dasharray: ${pct * 1.194} 119.4"/>
            </svg>
            <span class="b-gauge-i">${i + 1}</span>
          </div>
          <div class="b-gauge-body">
            <span class="b-gauge-k">${who}</span>
            <span class="b-gauge-v">${value.toLocaleString('ru-RU')}${kind === 'cash' ? ' ₽' : ''}</span>
            <span class="b-gauge-t">${title} · ${note}</span>
          </div>
        </div>`).join('')}
    </div>

    <div class="b-split" data-stagger>
      <span>Не переводится</span>
      <span>↛</span>
      <span>Не переводится</span>
    </div>
    <p class="b-split-note">
      XP нельзя обменять на рубли. Баллы не выводятся на карту.
      Заработок — единственный счёт в рублях.
    </p>
  </div>`;
}

/* ─────────── Growth ─────────── */
function beaconGrowth() {
  return `
  <div class="b-page">
    <button class="b-back" data-back>← назад</button>
    ${beaconTop()}

    <div class="b-pass-title" data-stagger>
      <span class="b-kicker">Growth Hub</span>
      <h1 class="b-h1">Кого ты<br>вывел<br>на свет</h1>
    </div>

    <div class="b-big-stats" data-stagger>
      <div><b>24</b><span>пришли по ссылке</span></div>
      <div><b>11</b><span>купили у партнёров</span></div>
      <div class="accent"><b>4 200 ₽</b><span>заработано</span></div>
    </div>

    <div class="b-ref" data-stagger>
      <code>t.me/SevastopolAIBot?start=${CC.user.bloggerCode}</code>
      <button class="b-ref-btn" data-copy="${CC.user.bloggerCode}">Скопировать</button>
    </div>

    <div class="b-stream">
      ${CC.events.map((e, i) => `
        <div class="b-beat" data-kind="${e.kind}" data-stagger>
          <span class="b-beat-spark"></span>
          <span class="b-beat-body">
            <b>${e.title}</b>
            <small>${e.sub} · ${e.t}</small>
          </span>
          ${e.amount ? `<span class="b-beat-amt">${e.amount}</span>` : ''}
        </div>`).join('')}
    </div>
  </div>`;
}

/* ─────────── Привилегии ─────────── */
function beaconPerks() {
  const perks = [
    ['Скидка 10%', 'Кофейня «Арка»', 'on'],
    ['Столик вне очереди', 'Ресторан «Бухта»', 'on'],
    ['Дегустация', 'Винодельня «Ласпи»', 'on'],
    ['Закрытые чтения', 'Книжный «Порт»', 'on'],
    ['Гостевой пропуск +1', 'CITY CODE', 'off'],
  ];
  return `
  <div class="b-page">
    <button class="b-back" data-back>← назад</button>
    ${beaconTop()}
    <div class="b-pass-title">
      <span class="b-kicker">Привилегии</span>
      <h1 class="b-h1">Что светится<br>для тебя</h1>
    </div>
    <div class="b-perks">
      ${perks.map(([t, w, st]) => `
        <div class="b-perk ${st === 'off' ? 'off' : ''}" data-stagger>
          <span class="b-perk-lamp"></span>
          <span class="b-perk-t">${t}</span>
          <span class="b-perk-w">${w}</span>
          ${st === 'off' ? '<span class="b-perk-lock">Founders Access</span>' : ''}
        </div>`).join('')}
    </div>
  </div>`;
}

function beaconLocked() {
  return `
  <div class="b-page">
    <button class="b-back" data-back>← назад</button>
    ${beaconTop()}
    <div class="b-lock">
      <div class="b-lock-orbit" aria-hidden="true">
        <span></span><span></span><span></span>
      </div>
      <span class="b-kicker">Partner Workspace</span>
      <h1 class="b-h1">Здесь светит<br>заведение</h1>
      <p>Подтверждение покупок, статистика программы и управление
         присутствием в клубе. Откроется после подключения.</p>
      <button class="b-cta" data-go="partners">Посмотреть, кто уже в клубе →</button>
    </div>
  </div>`;
}

/* ─────────── рендер ─────────── */
const BEACON_SCREENS = {
  home: beaconHome, passport: beaconPassport, partners: beaconPartners,
  wallet: beaconWallet, growth: beaconGrowth, perks: beaconPerks,
  partnerSpace: beaconLocked,
};

function beaconRender(screen) {
  const fn = BEACON_SCREENS[screen] || beaconHome;
  return `<div class="cc-screen enter" data-screen="${screen}">${fn()}</div>`;
}

Nav.init('#app', beaconRender);
Nav.stack = ['home'];
/* Сначала обработчик, потом первый рендер: иначе послеRender
   не успевает подписаться и экран остаётся прозрачным. */

Nav.afterRender = () => {
  fillBars(document);
  stagger(document);
  document.querySelectorAll('[data-copy]').forEach(b => {
    b.addEventListener('click', () => {
      navigator.clipboard?.writeText('https://t.me/SevastopolAIBot?start=' + b.dataset.copy);
      toast('Ссылка скопирована');
    });
  });
  document.querySelectorAll('[data-open]').forEach(b => {
    b.addEventListener('click', () => openPartnerBeacon(b.dataset.open));
  });
  const lamp = document.getElementById('bLamp');
  if (lamp) {
    lamp.addEventListener('click', () => {
      B.lit = !B.lit;
      lamp.classList.toggle('lit', B.lit);
      haptic(B.lit ? 'success' : 'light');
      const h = document.getElementById('bLampHint');
      if (h) h.textContent = B.lit ? 'QR активен · покажи на стойке' : 'нажми — загорится QR для стойки';
    });
  }
};

function openPartnerBeacon(id) {
  const p = CC.partners.find(x => x.id === id);
  if (!p) return;
  sheet(document.getElementById('sheet'), `
    <div class="b-sheet">
      <span class="b-sheet-bar" style="--h:${p.hue}"></span>
      <span class="b-kicker">${p.cat} · ${(p.dist / 1000).toFixed(1)} км</span>
      <h2>${p.name}</h2>
      <p class="b-sheet-story">${p.story}</p>
      <div class="b-sheet-rows">
        <div><span>бюджет</span><b>${p.budget}%</b></div>
        <div><span>вознаграждение</span><b>${p.reward}</b></div>
        <div><span>привилегия</span><b>${p.perks}</b></div>
      </div>
      <button class="b-cta" onclick="toast('Визит отмечен','ok')">Подтвердить визит →</button>
      <button class="b-link" data-close>Закрыть</button>
    </div>`);
  document.querySelector('[data-close]').addEventListener('click',
    () => closeSheet(document.getElementById('sheet')));
}

/* Первый рендер — только после того, как назначен afterRender.
   Иначе stagger не срабатывает и экран остаётся прозрачным. */
Nav.paint();
