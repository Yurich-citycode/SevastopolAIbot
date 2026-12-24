'use strict';

(() => {
  const app = document.getElementById('app');
  const tg = window.Telegram && window.Telegram.WebApp;
  const initData = tg ? tg.initData : '';
  const configuredApi = String(window.ECOSYSTEM_API_URL || '').trim();
  let apiBase = '';
  try {
    if (configuredApi) {
      const parsed = new URL(configuredApi);
      if (parsed.protocol !== 'https:' || parsed.pathname !== '/' || parsed.search || parsed.hash) throw new Error('API URL must be an HTTPS origin');
      apiBase = parsed.origin;
    } else if (!location.hostname.endsWith('github.io')) {
      apiBase = location.origin;
    }
  } catch (_) { apiBase = ''; }
  const state = {page:'passport',me:null,passport:null,activity:null,events:[],routes:[],checkinTargets:[],contributions:[],application:null,extra:{},issuedQr:null,routeQr:null,createdCampaign:null,memberPass:null,scannedMemberPass:null,dataExport:null,eraseResult:null,error:''};
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const date = v => v ? new Date(v).toLocaleString('ru-RU',{dateStyle:'medium',timeStyle:'short'}) : '—';
  const api = async (path, body) => {
    if (!initData) throw new Error('Открой паспорт через кнопку в Telegram.');
    if (!apiBase) throw new Error('Сервис паспорта временно недоступен. Попробуй позже.');
    const response = await fetch(new URL(path,apiBase).toString(),{method:body?'POST':'GET',headers:{'Content-Type':'application/json','X-Telegram-Init-Data':initData},body:body?JSON.stringify(body):undefined,cache:'no-store'});
    const result=await response.json().catch(()=>({ok:false,error:'Ответ сервера не разобран'}));
    if (!response.ok || result.ok===false) throw new Error(result.error || `Ошибка ${response.status}`);
    return result;
  };
  const refresh = async () => {
    state.error='';
    try {
      const [me,p,activity,events,routes,targets,contributions,application]=await Promise.all([
        api('/api/me'),api('/api/passport'),api('/api/activity'),api('/api/events'),api('/api/routes'),api('/api/checkin-targets'),api('/api/contributions'),api('/api/creator/application')
      ]);
      state.me=me.user;state.passport=p.passport;state.activity=activity;state.events=events.events||[];
      state.routes=routes.routes||[];state.checkinTargets=targets.targets||[];
      state.contributions=contributions.contributions||[];state.application=application.application;
    } catch(e){state.error=e.message;}
    render();
  };
  const nav=[['passport','Паспорт'],['activity','Активность'],['events','События'],['more','Разделы'],['settings','Приватность']];
  const header=(title,sub='CITY CODE · СЕВАСТОПОЛЬ')=>`<header class="live-head"><div class="live-brand"><i></i>${sub}</div><h1>${title}</h1></header>`;
  const empty=(text)=>`<div class="live-empty">${esc(text)}</div>`;
  const ROLE_LABELS = {
    user:'Житель', contributor:'Участник сообщества', verified_creator:'Подтверждённый автор',
    campaign_partner:'Партнёр кампании', organizer:'Организатор', venue_manager:'Представитель заведения',
    partner_manager:'Менеджер партнёров', moderator:'Модератор', admin:'Администратор', owner:'Владелец'
  };
  const ROLE_SCOPE_LABELS = {
    global:'вся экосистема', venue:'заведение', venue_branch:'филиал',
    event:'событие', location:'локация', route:'маршрут', route_point:'точка маршрута'
  };
  const XP_LABELS = {
    PASSPORT_CREATED:'Паспорт создан',
    REFERRAL_JOIN:'Приглашён новый участник',
    REFERRAL_ALIVE_7D:'Приглашённый участник проявил активность',
    CLUB_APPLY:'Заявка на вступление отправлена',
    CLUB_PAID_YEAR:'Годовое членство оформлено',
    PLACE_ACCEPTED:'Предложенное место добавлено',
    PLACE_FIX_ACCEPTED:'Исправление информации принято',
    ROUTE_ACCEPTED:'Маршрут добавлен',
    REVIEW_ACCEPTED:'Отзыв принят',
    EVENT_CHECKIN:'Посещение события подтверждено',
    MEMBER_REFERRAL_PAID:'Приглашённый участник оформил членство',
    PARTNER_NODE_CONNECTED:'Партнёр подключён',
    PARTNER_NODE_30D:'Активность партнёра подтверждена',
    CITYCODE_GRANT_UNLOCKED:'Открыт доступ к CITY CODE',
    CFA_CALL:'Выполнено действие с ЦФА',
    QUALIFIED_REFERRAL_INVITER:'Бонус за приглашённого участника',
    QUALIFIED_REFERRAL_INVITEE:'Бонус за участие по приглашению',
    GEO_CHECKIN:'Посещение подтверждено'
  };
  const ENTITY_LABELS = {
    location:'Локация', venue_branch:'Заведение', route:'Маршрут',
    route_point:'Точка маршрута', event:'Событие', venue:'Партнёр'
  };
  const CONTRIBUTION_LABELS = {
    photo:'Фотоматериал', note:'Заметка', condition:'Состояние места',
    correction:'Исправление', place_suggestion:'Новое место', route_suggestion:'Новый маршрут'
  };
  const MODERATION_LABELS = {
    pending:'На рассмотрении', approved:'Принято', rejected:'Отклонено', hidden:'Скрыто'
  };
  const roleLabel = role => ROLE_LABELS[String(role||'user')] || 'Житель';
  const membershipLabel = value => ({none:'Без членства',basic:'Базовое членство',founders:'Основатель'})[value] || 'Без членства';
  const entityLabel = value => ENTITY_LABELS[String(value||'').toLowerCase()] || 'Объект города';
  const contributionLabel = value => CONTRIBUTION_LABELS[String(value||'')] || 'Материал';
  const moderationLabel = value => MODERATION_LABELS[String(value||'')] || 'На рассмотрении';
  const activityLabel = value => XP_LABELS[String(value||'')] || 'Активность в городе';
  const checkinTitle = value => value==='accepted'?'Отметка подтверждена':value==='rejected'?'Отметка не подтверждена':'Отметка';
  const checkinMethodLabel = value => ({gps:'GPS',qr:'QR-код',bot:'В боте',organizer_confirm:'Подтверждение организатора',employee_confirm:'Подтверждение сотрудника'})[String(value||'')] || 'Проверка посещения';
  const registrationLabel = value => ({registered:'Запись подтверждена',requested:'Заявка отправлена',cancelled:'Запись отменена',attended:'Посещение подтверждено',no_show:'Неявка'})[String(value||'')] || 'Статус записи';
  const registrationModeLabel = value => ({open:'Свободная запись',request:'По заявке',request_only:'По заявке',closed:'Запись закрыта'})[String(value||'')] || 'Запись';
  const contributionTargets = type => {
    if(type==='event') return state.events.map(x=>({id:x.event_id,title:x.title,detail:x.address||''}));
    if(type==='location'||type==='venue_branch') return state.checkinTargets.filter(x=>x.entity_type===type).map(x=>({id:x.entity_id,title:x.title,detail:x.address||x.category||''}));
    if(type==='route') return state.routes.map(x=>({id:x.route_id,title:x.title,detail:x.length||''}));
    if(type==='route_point') return state.routes.flatMap(r=>(r.points||[]).map(p=>({id:p.point_id,title:p.title,detail:r.title})));
    return [];
  };
  const contributionTargetOptions = type => {
    const rows=contributionTargets(type);
    const label=rows.length?'Выбери объект':'Опубликованных объектов пока нет';
    return `<option value="">${label} (для нового предложения можно оставить пустым)</option>`+
      rows.map(x=>`<option value="${esc(x.id)}">${esc(x.title)}${x.detail?' · '+esc(x.detail):''}</option>`).join('');
  };
  function passportView(){
    const p=state.passport,m=state.me;if(!p||!m)return empty('Загружаю паспорт…');
    const progress=m.progress?m.progress.percent:0;
    const extraRoles=(m.roles||[]).filter(r=>r.role!=='user');
    const roleItems=extraRoles.map(r=>`<span class="live-chip">${esc(roleLabel(r.role))} · ${esc(ROLE_SCOPE_LABELS[r.scope_type]||'по назначенному объекту')}</span>`).join('');
    return `${header('Твой паспорт')}
      <section class="live-card passport-card"><div class="live-label">CITY PASSPORT</div><div class="passport-id">${esc(p.passport_id)}</div><div class="passport-name">${esc(p.display_name||'Житель города')}</div><div class="passport-rank">${esc(m.rank)}</div><div class="passport-xp"><b>${Number(m.xp).toLocaleString('ru-RU')}</b><span>XP</span></div><div class="live-progress"><i style="width:${progress}%"></i></div><div class="live-meta"><span>Уровень ${m.level}</span><span>${esc(membershipLabel(m.membership))}</span></div></section>
      <section class="live-panel"><div class="live-row"><span>Telegram-профиль</span><b>подтверждён</b></div><div class="live-row"><span>Дата создания</span><b>${esc(date(p.created_at))}</b></div><div class="live-row"><span>Роль</span><b>${esc(roleLabel(m.role))}</b></div><div class="live-row"><span>Срок членства</span><b>${esc(p.membership_until?date(p.membership_until):'—')}</b></div></section>
      ${m.membership!=='none'?`<section class="live-panel"><h2>Пропуск CITY CODE</h2><p class="live-muted">Покажи одноразовый QR сотруднику партнёра для подтверждения привилегии. Код действует 2 минуты.</p><button class="live-button" data-action="show-member-pass">Показать QR-пропуск</button>${state.memberPass?`<img class="live-qr" alt="Временный пропуск CITY CODE" src="${state.memberPass.image}"><small class="live-muted">Действует до ${esc(date(state.memberPass.expires_at))}</small>`:''}</section>`:''}
      <section class="live-panel"><h2>О себе</h2><label>Город<input id="profile-city" maxlength="80" value="${esc(p.profile.city||'')}" placeholder="Севастополь"></label><label>Коротко о себе<textarea id="profile-bio" maxlength="500" placeholder="Что важно знать о тебе">${esc(p.profile.bio||'')}</textarea></label><label>Интересы через запятую<input id="profile-topics" maxlength="300" value="${esc((p.profile.topics||[]).join(', '))}" placeholder="море, история, маршруты"></label><button class="live-button" data-action="save-profile">Сохранить профиль</button></section>
      <section class="live-panel"><h2>Твои направления</h2><div class="live-chiprow">${roleItems||'<span class="live-muted">Дополнительных ролей пока нет.</span>'}</div></section>`;
  }
  function activityView(){
    if(!state.activity)return empty('Загружаю историю…');
    const items=[
      ...(state.activity.xp||[]).map(x=>({
        type:'xp',date:x.occurred_at,title:activityLabel(x.event_type),
        sub:x.entity_type?entityLabel(x.entity_type):'',
        value:`${x.amount>0?'+':''}${x.amount} XP`
      })),
      ...(state.activity.checkins||[]).map(x=>({
        type:'check',date:x.occurred_at,title:checkinTitle(x.status),
        sub:[entityLabel(x.entity_type),checkinMethodLabel(x.method)].filter(Boolean).join(' · '),
        value:x.distance_m==null?'':`${x.distance_m} м`
      }))
    ].sort((a,b)=>String(b.date).localeCompare(String(a.date)));
    return `${header('История','CITY PASSPORT · АКТИВНОСТЬ')}<section class="live-panel"><h2>Действия и XP</h2>${items.length?items.map(x=>`<article class="live-event"><div><b>${esc(x.title)}</b><small>${esc(x.sub)}${x.sub?' · ':''}${esc(date(x.date))}</small></div><strong>${esc(x.value)}</strong></article>`).join(''):empty('Пока нет записей. Баллы появляются за подтверждённые действия в городе.')}</section>`;
  }
  function eventsView(){
    return `${header('События','ГОРОД · РЕГИСТРАЦИЯ')}<section class="live-panel"><h2>Опубликованные события</h2>${state.events.length?state.events.map(e=>`<article class="live-event live-event-card"><div><b>${esc(e.title)}</b><small>${esc(date(e.starts_at))}${e.address?` · ${esc(e.address)}`:''}</small><small>${Number(e.registered_count||0)} участников · ${esc(registrationModeLabel(e.registration_mode))}</small></div><div class="live-actions">${e.my_registration==='registered'||e.my_registration==='requested'?`<span class="live-chip">${esc(registrationLabel(e.my_registration))}</span><button class="live-button secondary" data-action="cancel-event" data-id="${esc(e.event_id)}">Отменить</button>`:`<button class="live-button" data-action="register-event" data-id="${esc(e.event_id)}">${e.registration_mode==='request'||e.registration_mode==='request_only'?'Запросить участие':'Записаться'}</button>`}${e.my_registration==='registered'&&['gps','gps_or_qr'].includes(e.checkin_mode)?`<button class="live-button secondary" data-action="event-checkin" data-id="${esc(e.event_id)}" ${state.passport?.consent_geo?'':'disabled'}>GPS-отметка</button>`:''}${e.my_registration==='registered'&&['qr','gps_or_qr'].includes(e.checkin_mode)?`<button class="live-button secondary" data-action="event-qr" data-id="${esc(e.event_id)}">Сканировать QR</button>`:''}</div></article>`).join(''):empty('Опубликованных будущих событий пока нет.')}</section>`;
  }
  function routesView(){
    const allowed=Boolean(state.passport&&state.passport.consent_geo);
    const canManage=['admin','owner'].includes(state.me?.role);
    return `${header('Маршруты','ГОРОД · ПРОГРЕСС И GPS')}<section class="live-panel"><p class="live-muted">Отметка по точке доступна только при включённом согласии на геолокацию. Расстояние проверяет сервер; XP начисляется только по действующим правилам бота.</p>${state.routes.length?state.routes.map(r=>`<article class="live-event"><div><b>${esc(r.title)}</b><small>${esc(r.length)} ${r.difficulty?`· ${esc(r.difficulty)}`:''} · ${Number(r.progress?.points_done||0)} из ${Number(r.progress?.points_total||0)} точек</small>${r.points?.length?r.points.map(p=>`<small>${p.visited?'✅':'⬜'} ${esc(p.title)}${p.mandatory?'':' · необязательная'}</small>`).join(''):empty('Для маршрута пока нет опубликованных точек RoutePoints.')}</div><div class="live-actions">${r.points?.filter(p=>!p.visited).map(p=>`<button class="live-button secondary" data-action="route-checkin" data-route="${esc(r.route_id)}" data-id="${esc(p.point_id)}" ${allowed?'':'disabled'}>📍 ${esc(p.title)}</button>${p.qr_available?`<button class="live-button secondary" data-action="route-qr" data-route="${esc(r.route_id)}" data-id="${esc(p.point_id)}" ${allowed?'':'disabled'}>Сканировать QR</button>`:''}${canManage?(p.qr_available?`<button class="live-button secondary" data-action="route-qr-revoke" data-qr-id="${esc(p.qr_id)}">Отозвать QR</button>`:`<button class="live-button secondary" data-action="route-qr-issue" data-route="${esc(r.route_id)}" data-id="${esc(p.point_id)}">Создать QR на 10 минут</button>`):''}`).join('')||''}</div></article>`).join(''):empty('Маршруты пока не загружены.')}${allowed?'':`<button class="live-button secondary" data-page="settings">Включить геолокацию в настройках</button>`}</section>${state.routeQr?`<section class="live-panel"><h2>QR-код точки</h2><img class="live-qr" alt="QR для отметки маршрута" src="${state.routeQr.image}"><small class="live-muted">Действует до ${esc(date(state.routeQr.expires_at))}. Код не выдаёт XP сам по себе — отметка всё равно требует GPS у точки.</small><button class="live-button secondary" data-action="route-qr-revoke" data-qr-id="${esc(state.routeQr.qr_id)}">Отозвать QR</button></section>`:''}`;
  }
  function checkinsView(){
    const allowed=Boolean(state.passport&&state.passport.consent_geo);
    return `${header('Отметиться рядом','ЛОКАЦИИ · МЕСТА')}<section class="live-panel"><p class="live-muted">GPS передаётся только после твоего согласия. Для check-in сервер проверит расстояние до опубликованной точки. Отметка не выдаёт XP.</p>${state.checkinTargets.length?state.checkinTargets.map(t=>`<article class="live-event"><div><b>${esc(t.title)}</b><small>${esc(t.category||'Локация')}${t.address?` · ${esc(t.address)}`:''}</small></div><div class="live-actions"><button class="live-button secondary" data-action="geo-checkin" data-type="${esc(t.entity_type)}" data-id="${esc(t.entity_id)}" ${allowed?'':'disabled'}>📍 Отметиться</button></div></article>`).join(''):empty('Пока нет опубликованных точек с координатами.')}${allowed?'':`<button class="live-button secondary" data-page="settings">Включить геолокацию в настройках</button>`}</section>`;
  }
  function contributionView(){
    const canPublic=state.passport&&state.passport.consent_public_content;
    return `${header('Мои вклады','ПРЕДЛОЖЕНИЯ · ИСТОРИЯ')}
      <section class="live-panel"><h2>Предложить новое место</h2><p class="live-muted">Для добавления нового заведения или городской точки доступна отдельная публичная форма. Она по-прежнему отправляет заявку напрямую в Sevastopol AI.</p><a class="live-button" href="https://yurich-citycode.github.io/YuRichHUB/suggest.html" target="_blank" rel="noopener">Открыть форму Suggest</a></section>
      <section class="live-panel"><h2>Предложить изменение или материал</h2>
        <label>Объект каталога<select id="contribution-entity-type"><option value="event">Событие</option><option value="location" selected>Локация</option><option value="venue_branch">Заведение</option><option value="route">Маршрут</option><option value="route_point">Точка маршрута</option></select></label>
        <label>К какой карточке относится предложение<select id="contribution-entity-id">${contributionTargetOptions('location')}</select></label>
        <label>Тип материала<select id="contribution-kind"><option value="note">Заметка</option><option value="photo">Фотоматериал</option><option value="condition">Состояние / доступность</option><option value="correction">Исправление информации</option><option value="place_suggestion">Предложить новую локацию</option><option value="route_suggestion">Предложить маршрут</option></select></label>
        <label>Текст или описание<textarea id="contribution-text" maxlength="2500" placeholder="Подробности, адрес, ориентир, уточнение или описание маршрута"></textarea></label>
        <label>Публичная HTTPS-ссылка на фото (необязательно)<input id="contribution-photo-url" type="url" maxlength="800" placeholder="https://…"></label>
        <label class="live-check"><input id="contribution-public" type="checkbox" ${canPublic?'':'disabled'}> Разрешаю показать материал публично после модерации</label>
        <button class="live-button" data-action="submit-contribution">Отправить</button>
      </section>
      <section class="live-panel"><h2>История моих предложений</h2>${state.contributions.length?state.contributions.map(c=>`<article class="live-event"><div><b>${esc(contributionLabel(c.contribution_type))} · ${esc(entityLabel(c.entity_type))}</b><small>${esc(c.text_content)} · ${esc(date(c.created_at))}</small>${c.photo_url?`<a href="${esc(c.photo_url)}" target="_blank" rel="noopener">Открыть фото</a>`:''}</div><span class="live-chip">${esc(moderationLabel(c.moderation_status))}</span></article>`).join(''):empty('Пока предложений нет.')}</section>`;
  }
  function settingsView(){
    if(state.eraseResult)return `${header('Запрос обработан','ПРИВАТНОСТЬ · ПОДТВЕРЖДЕНИЕ')}`+
      `<section class="live-panel"><h2>Данные обработаны</h2><p>${esc(state.eraseResult.message||'Запрос на удаление персональных данных выполнен.')}</p><small class="live-muted">Статус: ${esc(state.eraseResult.status||'processed')}. Исторический учёт членства может сохраняться обезличенно, если это требуется.</small></section>`;
    const p=state.passport;if(!p)return empty('Загружаю настройки…');
    const toggle=(key,label,desc)=>`<label class="privacy-row"><span><b>${label}</b><small>${desc}</small></span><input type="checkbox" data-privacy="${key}" ${p[key]?'checked':''}></label>`;
    return `${header('Приватность','НАСТРОЙКИ · ТВОЙ ВЫБОР')}
      <section class="live-panel"><h2>Согласия</h2>${toggle('public_profile','Публичный профиль','Показывать ограниченную карточку. Telegram ID и XP скрыты.')}${toggle('consent_geo','Геолокация','Разрешить GPS-проверку рядом с опубликованной точкой.')}${toggle('consent_public_content','Публичные материалы','Разрешить публикацию только после модерации.')}${toggle('consent_notifications','Уведомления','Разрешить сервисные уведомления.')}</section>
      <section class="live-panel"><h2>Мои данные</h2><p class="live-muted">Выгрузка включает паспорт, историю XP, отметки, заявки, роли, рефералы и историю участия. Координаты будут включены в личную выгрузку только для собственных GPS-отметок.</p><button class="live-button secondary" data-action="export-data">Подготовить личную выгрузку</button>
        ${state.dataExport?`<label>Личная выгрузка JSON<textarea id="personal-export" readonly rows="12">${esc(JSON.stringify(state.dataExport,null,2))}</textarea></label><button class="live-button" data-action="copy-export">Скопировать JSON</button>`:''}
      </section>
      ${!state.eraseResult?`<section class="live-panel"><h2>Удаление моих данных</h2><p class="live-muted">Будут удалены персональные действия, роли, публикации, заявки, реферальные связи, история чек-инов и XP. Исторический учёт оплаченного членства может быть обезличенно сохранён, если этого требует бухгалтерский учёт. Публичные объекты, созданные тобой, будут архивированы.</p><label>Для подтверждения введи DELETE<input id="forget-confirm" maxlength="6" autocomplete="off" placeholder="DELETE"></label><button class="live-button secondary" data-action="forget-self">Удалить мои данные</button></section>`:''}
    return `${header('Приватность','НАСТРОЙКИ · ТВОЙ ВЫБОР')}
      <section class="live-panel"><h2>Согласия</h2>${toggle('public_profile','Публичный профиль','Показывать ограниченную карточку. Telegram ID и XP скрыты.')}${toggle('consent_geo','Геолокация','Разрешить GPS-проверку рядом с опубликованной точкой.')}${toggle('consent_public_content','Публичные материалы','Разрешить публикацию только после модерации.')}${toggle('consent_notifications','Уведомления','Разрешить сервисные уведомления.')}</section>
      <section class="live-panel"><h2>Мои данные</h2><p class="live-muted">Выгрузка включает паспорт, историю XP, отметки, заявки, роли, рефералы и историю участия. Координаты будут включены в личную выгрузку только для собственных GPS-отметок.</p><button class="live-button secondary" data-action="export-data">Подготовить личную выгрузку</button>
        ${state.dataExport?`<label>Личная выгрузка JSON<textarea id="personal-export" readonly rows="12">${esc(JSON.stringify(state.dataExport,null,2))}</textarea></label><button class="live-button" data-action="copy-export">Скопировать JSON</button>`:''}
      </section>
      ${!state.eraseResult?`<section class="live-panel"><h2>Удаление моих данных</h2><p class="live-muted">Будут удалены персональные действия, роли, публикации, заявки, реферальные связи, история чек-инов и XP. Исторический учёт оплаченного членства может быть обезличенно сохранён, если этого требует бухгалтерский учёт. Публичные объекты, созданные тобой, будут архивированы.</p><label>Для подтверждения введи DELETE<input id="forget-confirm" maxlength="6" autocomplete="off" placeholder="DELETE"></label><button class="live-button secondary" data-action="forget-self">Удалить мои данные</button></section>`:''}
    `;
  }
  function creatorView(){
    const application=state.application;
    const statuses={
      applicant:'На рассмотрении', verified_creator:'Автор подтверждён',
      campaign_partner:'Партнёр подтверждён', suspended:'Доступ приостановлен', rejected:'Заявка отклонена'
    };
    const accepted=application&&['verified_creator','campaign_partner'].includes(application.status);
    const pending=application&&application.status==='applicant';
    const canApply=!application||['rejected','suspended'].includes(application.status);
    return `${header('Автор и партнёр','СООБЩЕСТВО · ПРОЕКТЫ')}
      <section class="live-panel"><h2>Статус заявки</h2>
        ${application?`<div class="live-chip">${esc(statuses[application.status]||'Заявка получена')}</div><p class="live-muted">${pending?'Заявка принята и ожидает рассмотрения.':accepted?'Статус подтверждён. Доступные разделы появятся в зависимости от назначенных прав.':esc(application.review_reason||'По этой заявке принято решение.')} </p><small class="live-muted">Подана: ${esc(date(application.created_at))}${application.reviewed_at?` · Рассмотрена: ${esc(date(application.reviewed_at))}`:''}</small>`:empty('Заявка ещё не подавалась.')}
      </section>
      ${canApply?`<section class="live-panel"><h2>${application?'Подать новую заявку':'Расскажи о своём проекте'}</h2><p class="live-muted">Этот раздел для авторов городских материалов, создателей проектов и партнёров, которые хотят участвовать в развитии городской экосистемы.</p>
        <label>Название проекта или организации<input id="creator-brand" maxlength="120" placeholder="Название проекта"></label>
        <label>Город<input id="creator-city" maxlength="80" value="Севастополь"></label>
        <label>Ссылки на проект (каждая с новой строки)<textarea id="creator-links" maxlength="1000" placeholder="Сайт, канал или портфолио"></textarea></label>
        <label>Темы и направления через запятую<input id="creator-topics" maxlength="300" placeholder="Маршруты, история, культура"></label>
        <label>Контакт для связи<input id="creator-contact" maxlength="120" placeholder="@username или телефон"></label>
        <label class="live-check"><input id="creator-consent" type="checkbox"> Согласен(на) на обработку данных заявки для рассмотрения</label>
        <button class="live-button" data-action="creator-apply">Отправить заявку</button>
      </section>`:''}
      ${accepted?`<section class="live-panel"><h2>Доступные возможности</h2><p class="live-muted">Твои полномочия определяются назначенной ролью. Доступные инструменты появятся в разделе «Разделы».</p></section>`:''}`;
  }
  function moreView(){
    const roles=new Set((state.me?.roles||[]).map(r=>r.role));
    const links=[['routes','Маршруты','Точки, посещения и прогресс'],['checkins','Отметиться рядом','Опубликованные локации и места'],['partners','Партнёры города','Проверенные заведения'],['perks','Привилегии','Условия партнёров'],['contribute','Мои вклады','Предложения и история проверки'],['creator','Автор / партнёр','Заявка на участие в развитии города']];
    if(roles.has('verified_creator')||roles.has('campaign_partner')||roles.has('organizer')||roles.has('venue_manager')||roles.has('partner_manager')||roles.has('owner')||roles.has('admin'))links.push(['growth','Реферальные кампании','Ссылки, атрибуция и подтверждённые действия']);
    if(roles.has('organizer')||roles.has('venue_manager')||roles.has('partner_manager')||roles.has('owner')||roles.has('admin'))links.push(['workspace','Кабинет роли','События и объекты в назначенном scope']);
    if(roles.has('owner')||roles.has('admin'))links.push(['admin','Администрирование','Очередь модерации и контроль доступа']);
    return `${header('Разделы','CITY PASSPORT · ЭКОСИСТЕМА')}<section class="live-panel">${links.map(([id,title,desc])=>`<button class="live-menu-item" data-page="${id}"><b>${title}</b><small>${desc}</small><span>Открыть →</span></button>`).join('')}</section>`;
  }
  function extraView(key,title,sub,renderBody){
    const data=state.extra[key];
    if(!data)return `${header(title,sub)}${empty('Загрузка…')}`;
    if(data.error)return `${header(title,sub)}<div class="live-alert">${esc(data.error)}</div>`;
    return `${header(title,sub)}${renderBody(data)}`;
  }
  function partnersView(){return extraView('partners','Партнёры','ГОРОД · ВЕРИФИЦИРОВАННЫЕ МЕСТА',d=>`<section class="live-panel">${d.partners.length?d.partners.map(p=>`<article class="live-event"><div><b>${esc(p.title)}</b><small>${p.branches.map(b=>`${esc(b.title)}${b.address?' · '+esc(b.address):''}`).join('<br>')||'Филиалы уточняются'}</small></div><span class="live-chip">проверен</span></article>`).join(''):empty('В каталоге пока нет опубликованных заведений.')}</section>`);}
  function perksView(){return extraView('perks','Привилегии','CITY CODE · УСЛОВИЯ',d=>`<section class="live-panel">${d.perks.length?d.perks.map(p=>`<article class="live-event"><div><b>${esc(p.title)}</b><small>${esc(p.partner_title)} · ${esc(p.benefit_value)} · до ${esc(date(p.ends_at))}</small></div><span class="live-chip">${esc(p.benefit_type)}</span></article>`).join(''):empty('Активных привилегий пока нет. Активировать выгоду может только подтверждённый сотрудник филиала.')}</section>`);}
  function growthView(){
    const roles=new Set((state.me?.roles||[]).map(r=>r.role));
    const canReward=(state.me?.roles||[]).some(r=>(r.permissions||[]).includes('issue_reward'));
    const kinds=[];
    if(roles.has('verified_creator')||roles.has('campaign_partner')||roles.has('owner')||roles.has('admin'))kinds.push(['creator','Авторская']);
    if(roles.has('partner_manager')||roles.has('venue_manager')||roles.has('owner')||roles.has('admin'))kinds.push(['partner','Партнёрская']);
    if(roles.has('organizer')||roles.has('owner')||roles.has('admin'))kinds.push(['event','Событийная']);
    if(roles.has('owner')||roles.has('admin'))kinds.push(['general','Общая']);
    return extraView('growth','Реферальные кампании','ATTRIBUTION · QUALIFIED ACTIONS',d=>`<section class="live-panel"><h2>Создать кампанию</h2>
      <label>Тип кампании<select id="campaign-kind">${kinds.map(([v,t])=>`<option value="${v}">${t}</option>`).join('')}</select></label>
      <label>Тип области<select id="campaign-scope"><option value="global">Глобальная</option><option value="venue">Заведение</option><option value="event">Событие</option><option value="location">Локация</option><option value="route">Маршрут</option><option value="route_point">Точка маршрута</option><option value="venue_branch">Филиал</option></select></label>
      <label>ID области (для ограниченной кампании)<input id="campaign-scope-id" maxlength="128" placeholder="ID заведения, события или точки"></label>
      <label>Начало (местное время)<input id="campaign-start" type="datetime-local"></label>
      <label>Окончание (местное время)<input id="campaign-end" type="datetime-local"></label>
      <label>Что засчитывается<select id="campaign-qualification"><option value="geo_checkin">Подтверждённый гео-чек-ин</option><option value="event_attended">Подтверждённое посещение события</option><option value="approved_contribution">Одобренный вклад</option></select></label>
      ${canReward?`<div class="live-row"><label>XP пригласившему<input id="campaign-inviter-xp" type="number" min="0" max="10000" value="0"></label><label>XP приглашённому<input id="campaign-invitee-xp" type="number" min="0" max="10000" value="0"></label></div>`:'<p class="live-muted">У этой роли нет права issue_reward. Кампанию можно создать без XP-наград; выдача наград требует отдельного разрешения в конкретной области.</p>'}
      <p class="live-muted">Переход по ссылке и команда /start не дают XP. Награда начисляется только после подтверждённого действия и записывается в основной паспорт каждого участника.</p>
      <label>Лимит приглашений (необязательно)<input id="campaign-max-uses" type="number" min="1" placeholder="Без лимита"></label>
      <button class="live-button" data-action="create-campaign" ${kinds.length?'':'disabled'}>Создать кампанию</button>
      <p class="live-muted">Сам переход по ссылке и команда /start не дают XP. Атрибуция фиксируется отдельно, награда возможна только после выбранного подтверждённого действия.</p>
      ${state.createdCampaign?`<div class="live-alert"><b>Кампания создана</b><br>Код: <code>${esc(state.createdCampaign.code)}</code><br><a href="${esc(state.createdCampaign.deep_link)}">${esc(state.createdCampaign.deep_link)}</a></div>`:''}
      </section><section class="live-panel"><h2>Мои кампании</h2>${d.campaigns.length?d.campaigns.map(c=>`<article class="live-event"><div><b>${esc(c.code)} · ${esc(c.kind)}</b><small>${esc(c.qualification_event)} · ${esc(date(c.ends_at))}</small></div><span class="live-chip">использовано ${c.uses}</span></article>`).join(''):empty('Активных кампаний нет.')}</section><section class="live-panel"><h2>Реферальный путь</h2>${Object.entries(d.referrals||{}).map(([k,v])=>`<div class="live-row"><span>${esc(k)}</span><b>${Number(v)}</b></div>`).join('')||empty('Атрибуций пока нет.')}</section>`);
  }
  function workspaceView(){
    const roles=new Set((state.me?.roles||[]).map(r=>r.role));
    const canManageVenue=roles.has('venue_manager')||roles.has('partner_manager')||roles.has('owner')||roles.has('admin');
    const canOrganize=roles.has('organizer')||roles.has('owner')||roles.has('admin');
    return extraView('workspace','Кабинет роли','WORKSPACE · НАЗНАЧЕННЫЕ ОБЪЕКТЫ',d=>{
      const venues=d.workspace.filter(x=>x.venue_id);
      const events=d.workspace.filter(x=>x.event_id);
      return `
        <section class="live-panel"><h2>Мои заведения</h2>
          ${venues.map(v=>`<article class="live-event"><div><b>${esc(v.title)}</b><small>${esc(v.venue_id)} · ${esc(v.status)} · ${v.verified?'проверено':'ожидает проверки'}</small>
            ${(v.branches||[]).map(b=>`<small>${esc(b.title)} · ${esc(b.address||'адрес не указан')} · ${esc(b.status)} · ID: ${esc(b.branch_id)}</small>`).join('')||'<small>Филиалы ещё не добавлены</small>'}
          </div></article>`).join('')||empty('Пока нет заведений в твоей области доступа.')}
        </section>
        ${canManageVenue?`
        <section class="live-panel"><h2>Создать заведение</h2>
          <label>Название<input id="new-venue-title" maxlength="180" placeholder="Название бренда или заведения"></label>
          <button class="live-button" data-action="create-venue">Создать черновик заведения</button>
          <p class="live-muted">Черновик доступен только владельцу и не появится в публичном каталоге до проверки и публикации.</p>
        </section>
        <section class="live-panel"><h2>Добавить филиал</h2>
          <label>ID заведения<input id="new-branch-venue-id" maxlength="128" placeholder="venue_…"></label>
          <label>Название филиала<input id="new-branch-title" maxlength="180" placeholder="Например, Проспект Нахимова"></label>
          <label>Адрес<input id="new-branch-address" maxlength="240"></label>
          <div class="live-row"><label>Широта<input id="new-branch-lat" type="number" step="any"></label><label>Долгота<input id="new-branch-lon" type="number" step="any"></label></div>
          <button class="live-button" data-action="create-branch">Добавить черновик филиала</button>
        </section>
        <section class="live-panel"><h2>Привилегия CITY CODE</h2>
          <label>ID заведения<input id="new-perk-venue-id" maxlength="128" placeholder="venue_…"></label>
          <label>Название условия<input id="new-perk-title" maxlength="180" placeholder="Например, скидка участнику"></label>
          <label>Тип выгоды<select id="new-perk-type"><option value="percent">Процент</option><option value="fixed">Фиксированная сумма</option><option value="offer">Специальное предложение</option><option value="other">Другое</option></select></label>
          <label>Размер или описание<input id="new-perk-value" maxlength="240" placeholder="Например, 5%"></label>
          <label>Начало (местное время)<input id="new-perk-start" type="datetime-local"></label>
          <label>Окончание (местное время)<input id="new-perk-end" type="datetime-local"></label>
          <label>Филиалы (ID через запятую, необязательно)<input id="new-perk-branches" maxlength="1000"></label>
          <label>Лимит применений (необязательно)<input id="new-perk-max" type="number" min="1"></label>
          <button class="live-button" data-action="create-privilege">Сохранить привилегию</button>
          <p class="live-muted">Привилегия хранится отдельно от XP. Публично она появится после проверки заведения и филиала.</p>
        </section>
        <section class="live-panel"><h2>Подтвердить привилегию</h2>
          <label>Условие<select id="redeem-privilege-id">${(d.perks||[]).map(p=>`<option value="${esc(p.privilege_id)}">${esc(p.partner_title)} · ${esc(p.title)} · ${esc(p.benefit_value)}</option>`).join('')}</select></label>
          <label>Филиал<select id="redeem-branch-id">${venues.flatMap(v=>(v.branches||[]).map(b=>({venue:v,branch:b}))).map(x=>`<option value="${esc(x.branch.branch_id)}">${esc(x.venue.title)} · ${esc(x.branch.title)}</option>`).join('')}</select></label>
          <button class="live-button secondary" data-action="scan-member-pass" ${(d.perks||[]).length?'':'disabled'}>Сканировать QR-пропуск участника</button>
          <p class="live-muted">${state.scannedMemberPass?'QR-пропуск считан. Он одноразовый и действует ограниченное время.':'Сотрудник сканирует QR с экрана паспорта участника.'}</p>
          <button class="live-button" data-action="redeem-privilege" ${state.scannedMemberPass&&(d.perks||[]).length?'':'disabled'}>Подтвердить применение</button>
        </section>`:''}
        ${canOrganize?`<section class="live-panel"><h2>Мои события</h2>
          ${events.map(x=>{
            const ops=d.eventOps?.[x.event_id]||{requested:[],registered:[]};
            return `<article class="live-event"><div><b>${esc(x.title)}</b><small>${esc(x.event_id)} · ${esc(x.status)}</small></div>
              <div class="live-actions">${x.status==='draft'? `<button class="live-button" data-action="publish-event" data-id="${esc(x.event_id)}" data-lat="${esc(x.latitude??'')}" data-lon="${esc(x.longitude??'')}">Опубликовать</button>`:''}
              ${x.status==='published'&&['qr','gps_or_qr'].includes(x.checkin_mode)?`<button class="live-button secondary" data-action="issue-qr" data-id="${esc(x.event_id)}">Создать QR</button>`:''}</div>
              ${ops.requested.length?`<h3>Заявки на участие</h3>${ops.requested.map(r=>`<div class="live-row"><span>${esc(r.display_name||r.username||r.telegram_id)} · ${esc(r.telegram_id)}</span><div class="live-actions"><button class="live-button" data-action="event-registration-decision" data-event-id="${esc(x.event_id)}" data-user-id="${esc(r.telegram_id)}" data-approve="1">Принять</button><button class="live-button secondary" data-action="event-registration-decision" data-event-id="${esc(x.event_id)}" data-user-id="${esc(r.telegram_id)}" data-approve="0">Отклонить</button></div></div>`).join('')}`:''}
              ${ops.registered.length?`<h3>Подтверждённые участники</h3>${ops.registered.map(r=>`<div class="live-row"><span>${esc(r.display_name||r.username||r.telegram_id)} · ${esc(r.telegram_id)}</span><div class="live-actions"><button class="live-button" data-action="event-manual-attendance" data-event-id="${esc(x.event_id)}" data-user-id="${esc(r.telegram_id)}">Отметить присутствие</button><button class="live-button secondary" data-action="event-no-show" data-event-id="${esc(x.event_id)}" data-user-id="${esc(r.telegram_id)}">Не явился</button></div></div>`).join('')}`:''}
            </article>`;
          }).join('')||empty('Нет событий в назначенной области.')}
          <h2>Черновик события</h2>
          <label>Название<input id="new-event-title" maxlength="180"></label>
          <label>Тип<input id="new-event-type" maxlength="60" value="community"></label>
          <label>Начало (ISO 8601 с зоной)<input id="new-event-start" placeholder="2027-01-10T10:00:00Z"></label>
          <label>Окончание (ISO 8601 с зоной)<input id="new-event-end" placeholder="2027-01-10T12:00:00Z"></label>
          <label>Вместимость<input id="new-event-capacity" type="number" min="1"></label>
          <label>Регистрация<select id="new-event-registration"><option value="open">Свободная</option><option value="request">По запросу организатору</option><option value="closed">Закрыта</option></select></label>
          <label>Режим отметки<select id="new-event-checkin"><option value="none">Нет</option><option value="gps">GPS</option><option value="qr">QR</option><option value="manual">Вручную сотрудником</option><option value="gps_or_qr">GPS или QR</option></select></label>
          <label>Широта<input id="new-event-lat" type="number" step="any"></label>
          <label>Долгота<input id="new-event-lon" type="number" step="any"></label>
          <button class="live-button" data-action="create-event">Создать черновик события</button>
        </section>`:''}
        ${state.issuedQr?`<section class="live-panel"><h2>QR события</h2><img class="live-qr" alt="Одноразовый QR" src="${state.issuedQr.image}"><code>${esc(state.issuedQr.token)}</code><small class="live-muted">Секретный token показывается один раз.</small><button class="live-button secondary" data-action="revoke-qr" data-id="${esc(state.issuedQr.qr_id)}">Отозвать QR</button></section>`:''}
      `;
    });
  }
  function adminView(){return extraView('admin','Администрирование','RBAC · MODERATION · AUDIT',d=>`<section class="live-panel"><h2>Сводка</h2>${Object.entries(d.summary).map(([k,v])=>`<div class="live-row"><span>${esc(k)}</span><b>${Number(v)}</b></div>`).join('')}</section>
    <section class="live-panel"><h2>Заведения на проверке</h2>${(d.venueQueue?.venues||[]).map(v=>`<article class="live-event"><div><b>${esc(v.title)}</b><small>${esc(v.venue_id)} · владелец ${esc(v.owner_id)}</small></div><div class="live-actions"><button class="live-button" data-action="review-venue" data-kind="venue" data-id="${esc(v.venue_id)}" data-approve="1">Проверить и опубликовать</button><button class="live-button secondary" data-action="review-venue" data-kind="venue" data-id="${esc(v.venue_id)}" data-approve="0">В архив</button></div></article>`).join('')||empty('Черновиков заведений нет.')}
    <h2>Филиалы на проверке</h2>${(d.venueQueue?.branches||[]).map(b=>`<article class="live-event"><div><b>${esc(b.title)}</b><small>${esc(b.address)} · ${esc(b.branch_id)} · ${esc(b.venue_id)}</small></div><div class="live-actions"><button class="live-button" data-action="review-venue" data-kind="branch" data-id="${esc(b.branch_id)}" data-approve="1">Опубликовать</button><button class="live-button secondary" data-action="review-venue" data-kind="branch" data-id="${esc(b.branch_id)}" data-approve="0">В архив</button></div></article>`).join('')||empty('Черновиков филиалов нет.')}</section>
    <section class="live-panel"><h2>Материалы на проверке</h2>${d.contributions.map(c=>`<article class="live-event"><div><b>${esc(c.contribution_type)} · ${esc(c.entity_id)}</b><small>${esc(c.text_content)}</small></div><div class="live-actions"><button class="live-button" data-action="moderate" data-id="${esc(c.contribution_id)}" data-approve="1">Принять</button><button class="live-button secondary" data-action="moderate" data-id="${esc(c.contribution_id)}" data-approve="0">Отклонить</button></div></article>`).join('')||empty('Очередь пуста.')}</section>
    <section class="live-panel"><h2>Заявки авторов</h2>${d.applications.map(a=>`<article class="live-event"><div><b>${esc(a.brand_name||'Без названия')}</b><small>${esc(a.city)} · user ${esc(a.telegram_id)}</small></div><div class="live-actions"><button class="live-button" data-action="review-creator" data-id="${esc(a.application_id)}">Подтвердить автора</button></div></article>`).join('')||empty('Новых заявок нет.')}</section>
    <section class="live-panel"><h2>Роли и доступы</h2>
      <label>Telegram ID пользователя<input id="role-subject-id" type="number" min="1" placeholder="Например, 123456789"></label>
      <label>Роль<select id="role-name"><option value="contributor">Contributor</option><option value="verified_creator">Verified creator</option><option value="campaign_partner">Campaign partner</option><option value="organizer">Organizer</option><option value="venue_manager">Venue manager</option><option value="partner_manager">Partner manager</option><option value="moderator">Moderator</option></select></label>
      <label>Область доступа<select id="role-scope-type"><option value="global">Глобальная</option><option value="venue">Заведение</option><option value="venue_branch">Филиал</option><option value="event">Событие</option><option value="location">Локация</option><option value="route">Маршрут</option><option value="route_point">Точка маршрута</option></select></label>
      <label>ID области (пусто только для глобальной роли)<input id="role-scope-id" maxlength="128"></label>
      <label>Права через запятую<input id="role-permissions" maxlength="500" value="view,create" placeholder="view,create,edit"></label>
      <label>Срок действия (необязательно)<input id="role-expires" type="datetime-local"></label>
      <label>Причина назначения<input id="role-reason" maxlength="500" placeholder="Основание и зона ответственности"></label>
      <button class="live-button" data-action="grant-role">Назначить роль</button>
      <h3>Активные роли в доступной области</h3>
      ${(d.roles||[]).map(r=>`<article class="live-event"><div><b>${esc(r.role)} · ${esc(r.display_name||r.username||r.telegram_id)}</b><small>${esc(r.scope_type)}:${esc(r.scope_id||'global')} · ${esc(r.permissions.join(', '))}</small><small>${esc(r.reason||'')} · срок: ${esc(r.expires_at||'без срока')}</small></div><button class="live-button secondary" data-action="revoke-role" data-id="${esc(r.grant_id)}">Отозвать</button></article>`).join('')||empty('Нет активных ролей в доступной области.')}</section>`);}
  async function loadPageData(page){
    const calls={checkins:async()=>{const result=await api('/api/checkin-targets');state.checkinTargets=result.targets||[];return result;},partners:()=>api('/api/partners'),perks:()=>api('/api/perks'),growth:()=>api('/api/growth'),workspace:async()=>{const [w,p]=await Promise.all([api('/api/workspace'),api('/api/perks')]);const events=(w.workspace||[]).filter(x=>x.event_id);const pairs=await Promise.all(events.map(async e=>{try{const [requested,registered]=await Promise.all([api('/api/events/'+encodeURIComponent(e.event_id)+'/registrations'),api('/api/events/'+encodeURIComponent(e.event_id)+'/attendees')]);return[e.event_id,{requested:requested.registrations||[],registered:registered.registrations||[]}];}catch(_){return[e.event_id,{requested:[],registered:[]}];}}));return{...w,perks:p.perks||[],eventOps:Object.fromEntries(pairs)};},admin:async()=>{const [summary,contributions,applications,venueQueue,roles]=await Promise.all([api('/api/admin/summary'),api('/api/admin/contributions/queue',{status:'pending'}),api('/api/admin/creator-applications/queue',{}),api('/api/admin/venues/queue'),api('/api/admin/roles')]);return{summary:summary.summary,contributions:contributions.contributions,applications:applications.applications,venueQueue,roles:roles.roles||[]};}};
    if(!calls[page])return;
    state.extra[page]=null;render();
    try{state.extra[page]=await calls[page]();}catch(e){state.extra[page]={error:e.message};}
    render();
  }
  function render(){
    if(state.error&&!state.me){app.innerHTML=`<main class="live-shell">${header('Паспорт временно недоступен')}<section class="live-alert">${esc(state.error)}</section><button class="live-button" data-action="retry">Повторить</button><p class="live-muted">Не удалось загрузить данные паспорта. Попробуй ещё раз.</p></main>`;return;}
    const views={passport:passportView,activity:activityView,events:eventsView,routes:routesView,checkins:checkinsView,contribute:contributionView,settings:settingsView,more:moreView,partners:partnersView,perks:perksView,growth:growthView,workspace:workspaceView,admin:adminView,creator:creatorView};
    app.innerHTML=`<main class="live-shell">${state.error?`<div class="live-alert">${esc(state.error)}</div>`:''}${views[state.page]()}<nav class="live-nav">${nav.map(([id,label])=>`<button class="${state.page===id?'active':''}" data-page="${id}">${label}</button>`).join('')}</nav><div id="live-toast" class="live-toast" role="status"></div></main>`;
  }
  const toast=(msg)=>{const node=document.getElementById('live-toast');if(node){node.textContent=msg;node.classList.add('show');setTimeout(()=>node.classList.remove('show'),2600);}};
  const send=async(action,element)=>{
    try{
      if(action==='retry'){await refresh();return;}
      if(action==='export-data'){
        const result=await api('/api/me/export');
        state.dataExport=result.data;
        toast('Личная выгрузка подготовлена');
        render();return;
      }
      if(action==='copy-export'){
        if(!state.dataExport)throw new Error('Сначала подготовь личную выгрузку.');
        const value=JSON.stringify(state.dataExport,null,2);
        if(navigator.clipboard&&navigator.clipboard.writeText){
          await navigator.clipboard.writeText(value);toast('JSON скопирован');
        }else{
          const field=document.getElementById('personal-export');field.focus();field.select();
          toast('Выдели и скопируй JSON вручную');
        }
        return;
      }
      if(action==='forget-self'){
        const confirmation=document.getElementById('forget-confirm')?.value||'';
        if(confirmation!=='DELETE')throw new Error('Введи DELETE для подтверждения удаления.');
        if(!window.confirm('Подтвердить удаление персональных данных? Действие нельзя отменить.'))return;
        const result=await api('/api/me/forget',{confirm:'DELETE'});
        state.eraseResult=result;
        state.dataExport=null;state.memberPass=null;state.scannedMemberPass=null;
        state.passport=null;state.activity=null;state.events=[];state.routes=[];state.checkinTargets=[];state.contributions=[];
        toast('Запрос на удаление обработан');render();return;
      }
      if(action==='show-member-pass'){
        state.memberPass=await api('/api/passport/qr');
        toast('Временный QR-пропуск готов');render();return;
      }
      if(action==='scan-member-pass'){
        if(!tg||!tg.showScanQrPopup)throw new Error('Сканер доступен только в актуальной версии Telegram.');
        tg.showScanQrPopup({text:'Отсканируйте временный QR-пропуск участника CITY CODE'},scanned=>{
          const token=String(scanned||'').trim();
          if(!token){toast('QR-пропуск не распознан');return true;}
          state.scannedMemberPass=token;toast('Пропуск считан. Выберите условие и филиал.');state.page='workspace';render();return true;
        });return;
      }
      if(action==='redeem-privilege'){
        if(!state.scannedMemberPass)throw new Error('Сначала отсканируй QR-пропуск участника.');
        const privilegeId=document.getElementById('redeem-privilege-id').value;
        const branchId=document.getElementById('redeem-branch-id').value;
        if(!privilegeId||!branchId)throw new Error('Выбери условие и филиал.');
        const result=await api('/api/privileges/redeem',{member_pass:state.scannedMemberPass,privilege_id:privilegeId,branch_id:branchId,
          idempotency_key:crypto.randomUUID?crypto.randomUUID():`${Date.now()}-${Math.random()}`});
        state.scannedMemberPass=null;toast(result.duplicate?'Повторная операция: уже учтена':'Привилегия подтверждена');await loadPageData('workspace');return;
      }
      if(action==='save-profile'){
        const topics=document.getElementById('profile-topics').value.split(',').map(x=>x.trim()).filter(Boolean).slice(0,20);
        await api('/api/profile',{profile:{city:document.getElementById('profile-city').value,bio:document.getElementById('profile-bio').value,topics}});toast('Профиль сохранён');await refresh();return;
      }
      if(action==='register-event'||action==='cancel-event'){
        const r=await api('/api/events/register',{event_id:element.dataset.id,action:action==='cancel-event'?'cancel':'register'});toast(r.ok?`Статус: ${r.status}`:r.reason);await refresh();return;
      }
      if(action==='geo-checkin'||action==='route-checkin'){
        if(!state.passport?.consent_geo)throw new Error('Сначала включи согласие на геолокацию в настройках паспорта.');
        if(!navigator.geolocation)throw new Error('Геолокация не поддерживается устройством.');
        navigator.geolocation.getCurrentPosition(async pos=>{try{
          const common={lat:pos.coords.latitude,lon:pos.coords.longitude,accuracy_m:pos.coords.accuracy};
          const key=crypto.randomUUID?crypto.randomUUID():`${Date.now()}-${Math.random()}`;
          const result=action==='route-checkin'
            ?await api('/api/routes/checkins',{...common,route_id:element.dataset.route,point_id:element.dataset.id,method:'gps',idempotency_key:key})
            :await api('/api/checkins',{...common,entity_type:element.dataset.type,entity_id:element.dataset.id,method:'gps',idempotency_key:key});
          const check=result.checkin||{};
          toast(check.accepted||check.ok?'Отметка сохранена':`Не принято: ${check.reason||'проверь GPS и попробуй рядом с точкой'}`);
          await refresh();
        }catch(err){toast(err.message);}},err=>toast(`Геолокация: ${err.message}`),{enableHighAccuracy:true,timeout:15000,maximumAge:0});return;
      }
      if(action==='event-checkin'){
        const id=element.dataset.id;
        if(!navigator.geolocation)throw new Error('Геолокация не поддерживается устройством.');
        navigator.geolocation.getCurrentPosition(async pos=>{try{const r=await api('/api/checkins',{entity_type:'event',entity_id:id,method:'gps',lat:pos.coords.latitude,lon:pos.coords.longitude,accuracy_m:pos.coords.accuracy,idempotency_key:(crypto.randomUUID?crypto.randomUUID():`${Date.now()}-${Math.random()}`)});toast(r.checkin.accepted?'Посещение подтверждено':`Не принято: ${r.checkin.reason}`);await refresh();}catch(e){toast(e.message);}},err=>toast(`Геолокация: ${err.message}`),{enableHighAccuracy:true,timeout:15000,maximumAge:0});return;
      }
      if(action==='route-qr-issue'){
        state.routeQr=await api('/api/routes/qr',{route_id:element.dataset.route,point_id:element.dataset.id,ttl_seconds:600});
        toast('QR создан на 10 минут');await refresh();state.page='routes';render();return;
      }
      if(action==='route-qr-revoke'){
        const result=await api('/api/routes/qr/revoke',{qr_id:element.dataset.qrId});
        state.routeQr=null;toast(result.revoked?'QR отозван':'Активный QR не найден');await refresh();state.page='routes';render();return;
      }
      if(action==='route-qr'){
        if(!state.passport?.consent_geo)throw new Error('Сначала включи согласие на геолокацию в настройках паспорта.');
        if(!tg||!tg.showScanQrPopup)throw new Error('Сканер QR доступен только в актуальном Telegram.');
        const routeId=element.dataset.route,pointId=element.dataset.id;
        tg.showScanQrPopup({text:'Отсканируй QR точки, затем подтверди GPS рядом с ней'},text=>{
          let token=String(text||'').trim();
          try{const url=new URL(token);const start=url.searchParams.get('start')||'';if(start.startsWith('qr_'))token=start.slice(3);}catch(_){if(token.startsWith('qr_'))token=token.slice(3);}
          if(!token){toast('QR-код маршрута не распознан');return true;}
          if(!navigator.geolocation){toast('Геолокация не поддерживается устройством.');return true;}
          navigator.geolocation.getCurrentPosition(async pos=>{try{
            const result=await api('/api/routes/checkins',{route_id:routeId,point_id:pointId,method:'gps',qr_token:token,lat:pos.coords.latitude,lon:pos.coords.longitude,accuracy_m:pos.coords.accuracy,idempotency_key:crypto.randomUUID?crypto.randomUUID():`${Date.now()}-${Math.random()}`});
            toast(result.checkin?.ok?'QR и GPS подтверждены':`Не принято: ${result.checkin?.reason||'проверь точку'}`);await refresh();
          }catch(err){toast(err.message);}},err=>toast(`Геолокация: ${err.message}`),{enableHighAccuracy:true,timeout:15000,maximumAge:0});
          return true;
        });return;
      }
      if(action==='event-qr'){
        if(!tg||!tg.showScanQrPopup)throw new Error('Сканер QR доступен только в актуальном Telegram.');
        const id=element.dataset.id;
        tg.showScanQrPopup({text:'Наведите камеру на QR-код регистрации'},async text=>{try{const r=await api('/api/checkins',{entity_type:'event',entity_id:id,method:'qr',qr_token:String(text).trim(),idempotency_key:(crypto.randomUUID?crypto.randomUUID():`${Date.now()}-${Math.random()}`)});toast(r.checkin.accepted?'Посещение подтверждено':`Не принято: ${r.checkin.reason}`);await refresh();}catch(err){toast(err.message);}return true;});return;
      }
      if(action==='submit-contribution'){
        const entityType=document.getElementById('contribution-entity-type').value;
        const kind=document.getElementById('contribution-kind').value;
        const entityId=document.getElementById('contribution-entity-id').value.trim();
        const text=document.getElementById('contribution-text').value.trim();
        const photoUrl=document.getElementById('contribution-photo-url').value.trim();
        if(!text&&!photoUrl)throw new Error('Добавь описание или HTTPS-ссылку на фото.');
        if(kind==='place_suggestion'&&entityType!=='location')throw new Error('Новое место должно быть предложено в разделе локаций.');
        if(kind==='route_suggestion'&&entityType!=='route')throw new Error('Новый маршрут должен быть предложен в разделе маршрутов.');
        if(!['place_suggestion','route_suggestion'].includes(kind)&&!entityId)throw new Error('Укажи ID существующего объекта.');
        await api('/api/contributions',{entity_type:entityType,entity_id:entityId,kind,text,photo_url:photoUrl,
          consent_public:document.getElementById('contribution-public').checked});
        toast('Материал отправлен на модерацию');await refresh();state.page='contribute';render();return;
      }
      if(action==='creator-apply'){
        const consent=document.getElementById('creator-consent').checked;if(!consent)throw new Error('Нужно явно подтвердить согласие.');
        const links=document.getElementById('creator-links').value.split('\n').map(x=>x.trim()).filter(Boolean);
        const topics=document.getElementById('creator-topics').value.split(',').map(x=>x.trim()).filter(Boolean);
        await api('/api/creator/applications',{brand_name:document.getElementById('creator-brand').value,city:document.getElementById('creator-city').value,links,topics,contact:document.getElementById('creator-contact').value,consent:true});toast('Заявка отправлена');await refresh();return;
      }
      if(action==='create-campaign'){
        const localStart=document.getElementById('campaign-start').value;
        const localEnd=document.getElementById('campaign-end').value;
        if(!localStart||!localEnd)throw new Error('Укажи начало и окончание кампании.');
        const scopeType=document.getElementById('campaign-scope').value;
        const scopeId=document.getElementById('campaign-scope-id').value.trim();
        if(scopeType!=='global'&&!scopeId)throw new Error('Для ограниченной кампании нужен ID области.');
        const maxUses=document.getElementById('campaign-max-uses').value;
        const inviterInput=document.getElementById('campaign-inviter-xp');
        const inviteeInput=document.getElementById('campaign-invitee-xp');
        const inviterXp=inviterInput?Number(inviterInput.value||0):0;
        const inviteeXp=inviteeInput?Number(inviteeInput.value||0):0;
        if(!Number.isInteger(inviterXp)||!Number.isInteger(inviteeXp)||inviterXp<0||inviteeXp<0||inviterXp>10000||inviteeXp>10000)
          throw new Error('XP-награда должна быть целым числом от 0 до 10 000.');
        const payload={kind:document.getElementById('campaign-kind').value,scope_type:scopeType,scope_id:scopeId,
          starts_at:new Date(localStart).toISOString(),ends_at:new Date(localEnd).toISOString(),
          qualification_event:document.getElementById('campaign-qualification').value,
          inviter_xp:inviterXp,invitee_xp:inviteeXp,max_uses:maxUses?Number(maxUses):null};
        state.createdCampaign=await api('/api/campaigns',payload);
        toast('Кампания создана. Ссылка готова.');await loadPageData('growth');return;
      }
      if(action==='create-venue'){
        const title=document.getElementById('new-venue-title').value.trim();
        if(!title)throw new Error('Укажи название заведения.');
        const result=await api('/api/venues',{title});
        toast(`Черновик создан: ${result.venue_id}`);
        await refresh();state.page='workspace';await loadPageData('workspace');return;
      }
      if(action==='create-branch'){
        const venueId=document.getElementById('new-branch-venue-id').value.trim();
        const title=document.getElementById('new-branch-title').value.trim();
        if(!venueId||!title)throw new Error('Укажи ID заведения и название филиала.');
        const lat=document.getElementById('new-branch-lat').value;
        const lon=document.getElementById('new-branch-lon').value;
        const result=await api('/api/venues/branches',{venue_id:venueId,title,address:document.getElementById('new-branch-address').value,
          latitude:lat===''?null:Number(lat),longitude:lon===''?null:Number(lon)});
        toast(`Черновик филиала создан: ${result.branch_id}`);await loadPageData('workspace');return;
      }
      if(action==='create-privilege'){
        const start=document.getElementById('new-perk-start').value;
        const end=document.getElementById('new-perk-end').value;
        if(!start||!end)throw new Error('Укажи срок действия привилегии.');
        const branchIds=document.getElementById('new-perk-branches').value.split(',').map(x=>x.trim()).filter(Boolean).slice(0,100);
        const max=document.getElementById('new-perk-max').value;
        const result=await api('/api/venues/privileges',{venue_id:document.getElementById('new-perk-venue-id').value.trim(),
          title:document.getElementById('new-perk-title').value.trim(),benefit_type:document.getElementById('new-perk-type').value,
          benefit_value:document.getElementById('new-perk-value').value.trim(),starts_at:new Date(start).toISOString(),
          ends_at:new Date(end).toISOString(),branch_ids:branchIds,max_uses:max?Number(max):null});
        toast(`Привилегия сохранена: ${result.privilege_id}`);await loadPageData('workspace');return;
      }
      if(action==='create-event'){
        const capacity=document.getElementById('new-event-capacity').value;
        const lat=document.getElementById('new-event-lat').value,lon=document.getElementById('new-event-lon').value;const result=await api('/api/events/create',{title:document.getElementById('new-event-title').value,type:document.getElementById('new-event-type').value,starts_at:document.getElementById('new-event-start').value,ends_at:document.getElementById('new-event-end').value,capacity:capacity?Number(capacity):null,registration_mode:document.getElementById('new-event-registration').value,checkin_mode:document.getElementById('new-event-checkin').value,latitude:lat?Number(lat):null,longitude:lon?Number(lon):null});
        toast(`Черновик создан: ${result.event_id}`);await loadPageData('workspace');return;
      }
      if(action==='publish-event'){
        const payload={event_id:element.dataset.id,status:'published'};
        if(element.dataset.lat!==''&&element.dataset.lon!==''){payload.latitude=Number(element.dataset.lat);payload.longitude=Number(element.dataset.lon);payload.radius_m=100;payload.xp_reward=0;}
        await api('/api/events/publish',payload);toast('Событие опубликовано');await refresh();await loadPageData('workspace');return;
      }
      if(action==='issue-qr'){
        state.issuedQr=await api('/api/events/qr',{event_id:element.dataset.id});toast('QR создан: сохраните его до закрытия окна');render();return;
      }
      if(action==='revoke-qr'){
        await api('/api/events/qr/revoke',{qr_id:element.dataset.id,reason:'QR rotation'});state.issuedQr=null;toast('QR отозван');await loadPageData('workspace');return;
      }
      if(action==='event-registration-decision'){
        await api('/api/events/registration/decision',{event_id:element.dataset.eventId,telegram_id:Number(element.dataset.userId),approve:element.dataset.approve==='1',reason:'Решение организатора из Mini App'});
        toast(element.dataset.approve==='1'?'Участник принят':'Заявка отклонена');await loadPageData('workspace');return;
      }
      if(action==='event-manual-attendance'){
        await api('/api/events/attendance/manual',{event_id:element.dataset.eventId,telegram_id:Number(element.dataset.userId),reason:'Подтверждено организатором на месте'});
        toast('Присутствие зафиксировано');await loadPageData('workspace');return;
      }
      if(action==='event-no-show'){
        await api('/api/events/no-show',{event_id:element.dataset.eventId,telegram_id:Number(element.dataset.userId),reason:'Неявка отмечена организатором'});
        toast('Неявка зафиксирована');await loadPageData('workspace');return;
      }
      if(action==='moderate'){
        await api('/api/admin/contributions/decision',{contribution_id:element.dataset.id,approve:element.dataset.approve==='1',reason:'Решение из Mini App'});toast('Решение сохранено');await loadPageData('admin');return;
      }
      if(action==='grant-role'){
        const subjectId=Number(document.getElementById('role-subject-id').value);
        const scopeType=document.getElementById('role-scope-type').value;
        const scopeId=document.getElementById('role-scope-id').value.trim();
        const permissions=document.getElementById('role-permissions').value.split(',').map(x=>x.trim()).filter(Boolean);
        const reason=document.getElementById('role-reason').value.trim();
        const expiry=document.getElementById('role-expires').value;
        if(!Number.isSafeInteger(subjectId)||subjectId<=0)throw new Error('Укажи корректный Telegram ID.');
        if(scopeType!=='global'&&!scopeId)throw new Error('Для scoped-роли нужен ID области.');
        if(!permissions.length||!reason)throw new Error('Укажи права и причину назначения.');
        await api('/api/admin/roles/grant',{subject_id:subjectId,role:document.getElementById('role-name').value,
          scope_type:scopeType,scope_id:scopeId,permissions,expires_at:expiry?new Date(expiry).toISOString():null,reason});
        toast('Роль назначена');await loadPageData('admin');return;
      }
      if(action==='revoke-role'){
        await api('/api/admin/roles/revoke',{grant_id:element.dataset.id,reason:'Отзыв из панели администратора'});
        toast('Роль отозвана');await loadPageData('admin');return;
      }
      if(action==='review-venue'){
        const approved=element.dataset.approve==='1';
        const payload={item_type:element.dataset.kind,item_id:element.dataset.id,status:approved?'published':'archived',
          verified:element.dataset.kind==='venue'&&approved,reason:approved?'Проверено и опубликовано в Mini App':'Не прошло проверку'};
        await api('/api/admin/venues/decision',payload);toast(approved?'Объект опубликован':'Объект отправлен в архив');await loadPageData('admin');return;
      }
      if(action==='review-creator'){
        await api('/api/admin/creator-applications/decision',{application_id:element.dataset.id,status:'verified_creator',reason:'Проверено в Mini App'});toast('Заявка проверена');await loadPageData('admin');return;
      }
    }catch(e){toast(e.message);}
  };
  app.addEventListener('click',e=>{const page=e.target.closest('[data-page]');if(page){state.page=page.dataset.page;render();loadPageData(state.page);return;}const button=e.target.closest('[data-action]');if(button)send(button.dataset.action,button);});
  app.addEventListener('change',async e=>{
    const entityType=e.target.closest('#contribution-entity-type');
    if(entityType){
      const target=document.getElementById('contribution-entity-id');
      if(target)target.innerHTML=contributionTargetOptions(entityType.value);
      return;
    }
    const input=e.target.closest('[data-privacy]');
    if(!input)return;
    try{await api('/api/privacy',{[input.dataset.privacy]:input.checked});toast('Настройка сохранена');await refresh();}
    catch(err){input.checked=!input.checked;toast(err.message);}
  });
  if(tg){try{tg.ready();tg.expand();tg.setHeaderColor('#efe9df');tg.setBackgroundColor('#efe9df');}catch(_){}}
  refresh();
})();
