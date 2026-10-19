import {Avatar, Personalization} from './Personalization';
import {ProcessingPanel, AdminLogs, ProcessingDefaults} from './ProcessingPanel';
import {MeetingChatComposer} from './MeetingChatComposer';
import {Badge, Empty, Button, Modal, Form, Field, FileDrop} from './ui';
import {Libraries} from './SpeakerLibraries';
import React, {useEffect, useRef, useState, type ReactNode} from 'react';
import {createRoot} from 'react-dom/client';
import {QueryClient, QueryClientProvider, useQuery, useQueryClient} from '@tanstack/react-query';
import {Activity, ArrowLeft, ArrowUpRight, AudioLines, Check, ChevronRight, Download, FileText, Folder, LayoutDashboard, LogOut, MessageSquare, Moon, Plus, Search, Settings, Sun, Users, X} from 'lucide-react';
import {api, date, labels, setCsrf, timecode} from './api';
import './style.css';

const client = new QueryClient({defaultOptions:{queries:{retry:1, refetchOnWindowFocus:false}}});
const useData = (path:string) => useQuery({queryKey:[path],queryFn:()=>api(path)});
const field = (form:FormData, name:string) => String(form.get(name) || '');
const errorText = (error:unknown) => error instanceof Error ? error.message : 'Не удалось выполнить действие';
function Markdown({text}:{text:string}){
  const lines=text.split('\n');const blocks:ReactNode[]=[];
  for(let i=0;i<lines.length;i++){
    const line=lines[i];
    if(line.includes('|')&&i+1<lines.length&&/^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(lines[i+1])){
      const cells=(s:string)=>s.trim().replace(/^\||\|$/g,'').split('|').map(x=>x.trim());const headings=cells(line);const rows:string[][]=[];i+=2;
      while(i<lines.length&&lines[i].includes('|')&&lines[i].trim()){rows.push(cells(lines[i]));i++}i--;
      blocks.push(<div className="table-card" key={i}><table><thead><tr>{headings.map((h,n)=><th key={n}>{h}</th>)}</tr></thead><tbody>{rows.map((r,n)=><tr key={n}>{r.map((c,k)=><td key={k}>{c}</td>)}</tr>)}</tbody></table></div>);
    }else blocks.push(line.startsWith('### ')?<h3 key={i}>{line.slice(4)}</h3>:line.startsWith('## ')?<h2 key={i}>{line.slice(3)}</h2>:line.startsWith('# ')?<h1 key={i}>{line.slice(2)}</h1>:<p key={i}>{line.startsWith('- ')?'• '+line.slice(2):line||'\u00a0'}</p>);
  }
  return <article className="document">{blocks}</article>
}

function Auth({onLogin}:{onLogin:(value:any)=>void}) {
  const [mode,setMode] = useState<'login'|'register'>('login');
  return <div className="auth-layout">
    <div className="auth-story">
      <div className="brand"><span className="brand-mark"><AudioLines/></span>ProtoCall</div>
      <div>
        <span className="eyebrow">ОТ ВСТРЕЧИ К РЕШЕНИЯМ</span>
        <h1>Главное в разговоре.<br/>Порядок в решениях.</h1>
        <p>Запись, стенограмма и согласованный протокол — в одном рабочем пространстве.</p>
        <div className="wave">{Array.from({length:36},(_,i)=><i key={i} style={{height:18+Math.abs(Math.sin(i*1.7))*70}}/>)}</div>
        <div className="story-steps"><span>01 Запишите</span><span>02 Уточните</span><span>03 Сохраните</span></div>
      </div>
      <small>Локальные модели · Ваш сервер · Ваши данные</small>
    </div>
    <div className="auth-main"><div className="auth-box">
      <span className="eyebrow">РАБОЧЕЕ ПРОСТРАНСТВО</span>
      <h2>{mode==='register'?'Создать аккаунт':'Рады видеть вас'}</h2>
      <p className="muted">{mode==='register'?'Регистрация открыта. Начните работу без приглашения.':'Ваши совещания и решения всегда под рукой.'}</p>
      <Form key={mode} button={mode==='register'?'Зарегистрироваться':'Войти в ProtoCall'} submit={async data=>{
        const body:any={email:field(data,'email'),password:field(data,'password')};
        if(mode==='register') body.name=field(data,'name');
        onLogin(await api('/auth/'+mode,'POST',body));
      }}>
        {mode==='register'&&<Field label="Как вас зовут" name="name" required/>}
        <Field label="Электронная почта" name="email" type="email" required/>
        <Field label="Пароль" name="password" type="password" required/>
        {mode==='register'&&<small className="muted">Не менее 8 символов, включая латинскую букву.</small>}
      </Form>
      <div className="auth-links"><button onClick={()=>setMode(mode==='register'?'login':'register')}>{mode==='register'?'Уже есть аккаунт? Войти':'Создать аккаунт'}</button></div>
      <p className="muted" style={{fontSize:12,marginBottom:18}}>Забыли пароль? Обратитесь к администратору приложения: он сможет установить новый пароль.</p>
      <p className="privacy">Администраторы организации могут просматривать рабочие протоколы и переписку с моделью. Их действия фиксируются в журнале.</p>
    </div></div>
  </div>
}


function App(){
  const [auth,setAuth]=useState<any>(null);const [loading,setLoading]=useState(true);const [page,setPage]=useState('dashboard');const [selected,setSelected]=useState('');const [toast,setToast]=useState('');
  const qc=useQueryClient();
  const login=(value:any)=>{setCsrf(value.csrf);setAuth(value.user);setLoading(false)};
  useEffect(()=>{api('/auth/me').then(login).catch(()=>setLoading(false))},[]);
  useEffect(()=>{const expired=()=>{setAuth(null);setCsrf('');setPage('dashboard');setSelected('');qc.clear()};window.addEventListener('protocall-session-expired',expired);return()=>window.removeEventListener('protocall-session-expired',expired)},[qc]);
  useEffect(()=>{
    let saved='system';try{saved=localStorage.getItem('protocall-theme')||'system'}catch{}
    const preference=auth?.theme||saved;const theme=['light','dark','system'].includes(preference)?preference:'system';const media=matchMedia('(prefers-color-scheme: dark)');
    const apply=()=>{const resolved=theme==='system'?(media.matches?'dark':'light'):theme;document.documentElement.dataset.theme=resolved;document.querySelector('meta[name="theme-color"]')?.setAttribute('content',resolved==='dark'?'#17171c':'#f7f7fb')};
    apply();try{localStorage.setItem('protocall-theme',theme)}catch{}
    if(theme==='system')media.addEventListener('change',apply);
    return()=>media.removeEventListener('change',apply)
  },[auth?.theme]);
  useEffect(()=>{if(!toast)return;const id=setTimeout(()=>setToast(''),7000);return()=>clearTimeout(id)},[toast]);
  const navigate=(p:string,id='')=>{setPage(p);setSelected(id)};
  const action=async(fn:()=>Promise<unknown>,message='Сохранено')=>{try{await fn();setToast(message)}catch(e){setToast(errorText(e))}finally{await qc.invalidateQueries()}};
  if(loading)return <div className="loading">Загрузка ProtoCall…</div>;
  if(!auth)return <Auth onLogin={login}/>;
  return <div className="app-shell"><aside className="sidebar"><button className="brand" onClick={()=>navigate('dashboard')}><span className="brand-mark"><AudioLines/></span>ProtoCall<span className="brand-dot">•</span></button><div className="workspace"><span className="workspace-icon">П</span><div>Рабочее пространство<small>Протоколы совещаний</small></div></div><span className="nav-label">РАБОТА</span><nav>{[['dashboard','Обзор',LayoutDashboard],['meetings','Совещания',FileText],['libraries','Базы спикеров',Users],['templates','Шаблоны',Folder]].map(([id,label,Icon]:any)=><button key={id} className={page===id?'active':''} onClick={()=>navigate(id)}><Icon size={19}/>{label}{page===id&&<ChevronRight size={16}/>}</button>)}</nav><div className="sidebar-bottom"><div className="local-status"><i/>Модели на вашем сервере</div><button className="account" onClick={()=>navigate('profile')}><Avatar user={auth}/><div>{auth.name}<small>{auth.role==='admin'?'Администратор':'Пользователь'}</small></div><Settings size={17}/></button></div></aside><div className="main-shell"><header className="topbar"><div className="breadcrumbs">Рабочее пространство <ChevronRight size={14}/><strong>{{dashboard:'Обзор',meetings:'Совещания',libraries:'Базы спикеров',templates:'Шаблоны',profile:'Настройки'}[page]}</strong></div><div className="row"><button className="icon-button" aria-label="Настройки профиля" onClick={()=>navigate('profile')}><Settings size={19}/></button><span className="top-date">{new Date().toLocaleDateString('ru-RU',{day:'numeric',month:'long'})}</span><button className="icon-button" aria-label="Переключить тему" onClick={()=>action(async()=>{const theme=document.documentElement.dataset.theme==='dark'?'light':'dark';const user=await api('/auth/profile','PATCH',{name:auth.name,theme});setAuth(user)},'Тема изменена')}>{auth.theme==='dark'?<Sun size={20}/>:<Moon size={20}/>}</button></div></header><main>
    {(page==='dashboard'||page==='meetings')&&!selected&&<Meetings dashboard={page==='dashboard'} name={auth.name} navigate={navigate}/>}
    {page==='meetings'&&selected&&<MeetingDetail key={selected} id={selected} back={()=>navigate('meetings')} action={action}/>}
    {page==='libraries'&&<Libraries key={selected} selected={selected} navigate={navigate} action={action}/>}
    {page==='templates'&&<Templates action={action}/>}
    {page==='profile'&&<SettingsPage auth={auth} setAuth={value=>{setAuth(value);if(!value){setCsrf('');setPage('dashboard');setSelected('');qc.clear()}}} action={action}/>}
  </main><footer>ProtoCall <span>Рабочие материалы доступны администраторам организации</span></footer></div>{toast&&<div className="toast" role="status">{toast}<button aria-label="Закрыть уведомление" onClick={()=>setToast('')}><X size={16}/></button></div>}</div>
}
function SettingsPage({auth,setAuth,action}:{auth:any,setAuth:(user:any)=>void,action:Action}){
  const [tab,setTab]=useState('personalization');
  return <section className={tab==='personalization'?'narrow':''}><PageTitle title="Настройки" subtitle="Персонализация, безопасность и администрирование"/>
    <div className="tabs settings-tabs"><button className={tab==='personalization'?'active':''} onClick={()=>setTab('personalization')}>Персонализация</button>{auth.role==='admin'&&<button className={tab==='admin'?'active':''} onClick={()=>setTab('admin')}>Администрирование</button>}</div>
    {tab==='admin'&&auth.role==='admin'?<Admin action={action}/>:<Personalization auth={auth} setAuth={setAuth} logout={async all=>{await api(all?'/auth/logout-all':'/auth/logout','POST');setAuth(null)}}/>}
  </section>
}
function PageTitle({title,subtitle,children}:{title:string,subtitle:string,children?:ReactNode}){return <div className="page-title"><div><h1>{title}</h1><p>{subtitle}</p></div>{children}</div>}
function QueryError({query}:{query:any}){return query.error?<p className="error" role="alert">{errorText(query.error)} <button onClick={()=>query.refetch()}>Повторить</button></p>:null}

function Meetings({dashboard,name,navigate}:{dashboard:boolean,name:string,navigate:(page:string,id?:string)=>void}){
  const [search,setSearch]=useState('');const [offset,setOffset]=useState(0);const [archived,setArchived]=useState(false);const [create,setCreate]=useState(false);const query=useData('/meetings?q='+encodeURIComponent(search)+'&offset='+offset);const rows=(query.data||[]).filter((x:any)=>x.archived===archived);const qc=useQueryClient();
  return <><PageTitle title={dashboard?`Добрый день, ${name.split(' ')[0]}`:'Совещания'} subtitle={dashboard?'Сосредоточьтесь на разговоре. Мы поможем сохранить главное.':'Записи, стенограммы и протоколы вашей команды.'}><Button onClick={()=>setCreate(true)}><Plus size={18}/>Новое совещание</Button></PageTitle>{dashboard&&<><div className={'welcome-banner'+(query.data?.length?' compact':'')}><div><span className="eyebrow">МЕНЬШЕ РУТИНЫ. БОЛЬШЕ ЯСНОСТИ.</span><h2>Каждая встреча<br/>становится планом действий.</h2><p>Загрузите запись, проверьте решения с помощником<br/>и сохраните готовый протокол в Word.</p><button onClick={()=>setCreate(true)}>{query.data?.length?'Создать протокол':'Создать первый протокол'} <ArrowUpRight size={17}/></button></div><div className="banner-art"><div className="paper"><FileText size={25}/><i/><i/><i/><div className="paper-check"><Check size={20}/>Решения зафиксированы</div></div><span className="floating-wave"><AudioLines size={34}/></span></div></div><div className="stats"><div><span className="stat-icon lilac"><FileText/></span><div><small>Совещаний на странице</small><strong>{rows.length}</strong></div></div><div><span className="stat-icon mint"><Check/></span><div><small>Готовы к работе</small><strong>{rows.filter((x:any)=>x.status==='ready').length}</strong></div></div><div><span className="stat-icon peach"><Activity/></span><div><small>В обработке</small><strong>{rows.filter((x:any)=>['queued','processing'].includes(x.status)).length}</strong></div></div></div></>}
  <div className="section-heading"><h2>{dashboard?'Последние совещания':'Все совещания'}</h2><div className="row"><label className="search"><Search size={17}/><input aria-label="Поиск совещаний" placeholder="Найти совещание…" value={search} onChange={e=>{setSearch(e.target.value);setOffset(0)}}/></label><button className={'chip '+(archived?'selected':'')} onClick={()=>{setArchived(!archived);setOffset(0)}}>Архив</button></div></div><QueryError query={query}/><div className="table-card">{query.isLoading?<div className="empty">Загружаем совещания…</div>:rows.length?<table><thead><tr><th>СОВЕЩАНИЕ</th><th>ДАТА</th><th>СТАТУС</th><th>ВЕРСИЯ</th><th/></tr></thead><tbody>{rows.map((m:any)=><tr key={m.id} onClick={()=>navigate('meetings',m.id)}><td><div className="row"><span className="file-icon"><FileText size={20}/></span><div><button className="text-button">{m.title}</button><small>Протокол № {m.metadata_json.meeting_number}</small></div></div></td><td>{m.metadata_json.meeting_date}</td><td><Badge value={m.status}/></td><td>{m.current_version?`v${m.current_version}`:'—'}</td><td><ChevronRight size={17}/></td></tr>)}</tbody></table>:<Empty title={archived?'Архив пуст':'Здесь появятся ваши совещания'}>{search?'Попробуйте изменить поисковый запрос.':archived?'Архивированные совещания будут отображаться здесь.':'Загрузите первую запись, чтобы получить стенограмму и черновик протокола.'}{!archived&&!search&&<><br/><Button onClick={()=>setCreate(true)}>Создать совещание</Button></>}</Empty>}</div>{!!(query.data?.length||offset)&&<div className="pagination"><Button secondary disabled={!offset} onClick={()=>setOffset(Math.max(0,offset-50))}>Назад</Button><span>{query.data?.length?`${offset+1}–${offset+query.data.length}`:'Нет записей'}</span><Button secondary disabled={(query.data?.length||0)<50} onClick={()=>setOffset(offset+50)}>Далее</Button></div>}
  <Modal title="Новое совещание" open={create} onClose={()=>setCreate(false)}><NewMeeting onCreated={m=>{setCreate(false);qc.invalidateQueries();navigate('meetings',m.id)}}/></Modal></>
}
function NewMeeting({onCreated}:{onCreated:(m:any)=>void}){const [recording,setRecording]=useState<File|null>(null);const options=useData('/processing-options');const [refinement,setRefinement]=useState<boolean|null>(null);const libraries=useData('/libraries');const [library,setLibrary]=useState('');const detail=useQuery({queryKey:['/libraries/'+library],queryFn:()=>api('/libraries/'+library),enabled:!!library});return <Form button="Загрузить и обработать" submit={async data=>{if(!recording)throw new Error('Выберите запись совещания');data.set('file',recording);if(refinement!==null||options.data)data.set('diarization_lm_enabled',String(refinement??options.data.diarization_lm_enabled));onCreated(await api('/meetings','POST',data))}}><Field label="Название совещания" name="title" required/><div className="form-grid"><Field label="Дата" name="meeting_date" type="date" value={new Date().toLocaleDateString('en-CA')} required/><Field label="Номер протокола" name="meeting_number" required/></div><div className="form-grid"><Field label="Место" name="location"/><Field label="Секретарь" name="secretary_name"/></div><label>База спикеров<select name="library_id" value={library} onChange={e=>setLibrary(e.target.value)}><option value="">Без идентификации по базе</option>{libraries.data?.filter((x:any)=>!x.archived).map((l:any)=><option key={l.id} value={l.id}>{l.name}</option>)}</select></label>{library&&<p className="muted">Будут использованы все активные спикеры базы с готовыми образцами. Готовы: {detail.data?.speakers.filter((s:any)=>!s.archived&&s.samples.some((x:any)=>x.active&&x.status==='ready')).length??'…'}. Без готовых образцов: {detail.data?.speakers.filter((s:any)=>!s.archived&&!s.samples.some((x:any)=>x.active&&x.status==='ready')).length??'…'}.</p>}<label className="checkbox"><input type="checkbox" checked={refinement??options.data?.diarization_lm_enabled??true} onChange={e=>setRefinement(e.target.checked)}/>Уточнять разметку спикеров с помощью DiarizationLM</label><small className="muted">Уточняет распределение слов по спикерам. При ошибке обработка продолжится по исходной разметке.</small><FileDrop file={recording} onChange={setRecording} accept=".wav,.mp3,.m4a,.flac,.ogg,.mp4,.webm" label="Запись совещания"/><small className="muted">После обработки появится черновик. Экспорт в Word выполняется после вашего утверждения.</small></Form>}

type Action=(fn:()=>Promise<unknown>,message?:string)=>Promise<void>;
function MeetingDetail({id,back,action}:{id:string,back:()=>void,action:Action}){
  const query=useData('/meetings/'+id);const templates=useData('/templates');const qc=useQueryClient();const [tab,setTab]=useState('document');const [editing,setEditing]=useState(false);const [draft,setDraft]=useState('');const [base,setBase]=useState(0);const [chatText,setChatText]=useState('');const [wordTemplate,setWordTemplate]=useState('');const [transcriptSearch,setTranscriptSearch]=useState('');const [transcriptDraft,setTranscriptDraft]=useState<any>(null);const [saveError,setSaveError]=useState('');const [saving,setSaving]=useState(false);const [historyVersion,setHistoryVersion]=useState<any>(null);const audio=useRef<HTMLAudioElement>(null);const signature=useRef('');
  const m=query.data;const revision=m?.revisions?.[0];const currentDraft=useRef(draft);currentDraft.current=draft;
  useEffect(()=>{const stream=new EventSource('/api/meetings/'+id+'/events');stream.onmessage=e=>{const state=JSON.parse(e.data);if(state.deleted){back();qc.invalidateQueries();return}const next=JSON.stringify([state.status,state.stage,state.current_version,state.jobs.map((j:any)=>[j.id,j.status])]);if(signature.current!==next){signature.current=next;qc.invalidateQueries({queryKey:['/meetings/'+id]})}};return()=>stream.close()},[id,qc]);
  useEffect(()=>{if(revision&&!editing){setDraft(revision.text);setBase(revision.version)}},[revision?.version,editing]);
  useEffect(()=>{if(!editing||!draft.trim()||draft===revision?.text||saving||saveError)return;const timer=setTimeout(async()=>{setSaving(true);try{const r=await api('/meetings/'+id+'/revisions','POST',{text:draft,base_version:base});setBase(r.version);setSaveError('');await qc.invalidateQueries({queryKey:['/meetings/'+id]})}catch(e){setSaveError(errorText(e))}finally{setSaving(false)}},3000);return()=>clearTimeout(timer)},[draft,editing,base,revision?.text,id,qc,saving,saveError]);
  useEffect(()=>{const warn=(e:BeforeUnloadEvent)=>{if(editing&&draft!==revision?.text){e.preventDefault();e.returnValue=''}};window.addEventListener('beforeunload',warn);return()=>window.removeEventListener('beforeunload',warn)},[editing,draft,revision?.text]);
  const seek=(seconds:number)=>{if(audio.current){audio.current.currentTime=seconds;audio.current.play().catch(()=>{})}};
  if(!m)return <><QueryError query={query}/><div className="empty">Загрузка совещания…</div></>;
  const active=m.jobs.filter((j:any)=>['pending','queued','running'].includes(j.status));const chatBusy=active.some((j:any)=>j.kind==='chat');
  return <><button className="back" onClick={back}><ArrowLeft size={16}/>Все совещания</button><PageTitle title={m.title} subtitle={`Протокол № ${m.metadata_json.meeting_number} · ${m.metadata_json.meeting_date} · ${m.library_snapshot.name||'Без базы спикеров'}`}><Button secondary onClick={()=>{if(confirm('Удалить совещание «'+m.title+'», переписку и результаты? Активная обработка будет отменена.'))action(async()=>{await api('/meetings/'+id,'DELETE');back()},'Совещание удалено')}}>Удалить</Button><Button secondary onClick={()=>action(()=>api('/meetings/'+id+'/archive','PATCH',{active:m.archived}),m.archived?'Восстановлено':'Перенесено в архив')}>{m.archived?'Восстановить':'В архив'}</Button></PageTitle><div className="meeting-status"><Badge value={m.status}/><span>{labels[m.stage]||m.stage}</span>{active.length>0&&<span className="muted">Задание продолжится, даже если закрыть страницу</span>}</div>
  {m.jobs.filter((j:any)=>['failed','cancelled'].includes(j.status)).slice(0,2).map((j:any)=><div className="notice error-notice" key={j.id}>{j.error||labels[j.status]}<button onClick={()=>action(()=>api('/jobs/'+j.id+'/retry','POST'),'Задание поставлено в очередь')}>Повторить</button></div>)}
  {active.map((j:any)=><div className="task-line" key={j.id}><Activity size={15}/>{labels[j.kind]} · {labels[j.status]}<button onClick={()=>action(()=>api('/jobs/'+j.id+'/cancel','POST'),'Отмена запрошена; текущий вызов модели завершится')}>Отменить</button></div>)}
  <div className="meeting-layout"><section className="meeting-main"><div className="audio-card"><span className="file-icon"><AudioLines size={23}/></span><div><strong>Запись совещания</strong><small>Перейдите к фрагменту из стенограммы</small></div><audio ref={audio} controls preload="metadata" src={'/api/files/'+m.audio_id}/></div><div className="tabs">{[['document','Протокол'],['transcript','Стенограмма'],['history','История и файлы'],['results','Результаты и метрики'],['logs','Журнал обработки']].map(([key,label])=><button className={tab===key?'active':''} key={key} onClick={()=>setTab(key)}>{label}</button>)}</div>
  {tab==='document'&&(revision?<><div className="editor-toolbar"><span>Версия {revision.version} {m.approved_version===revision.version&&<span className="approved"><Check size={14}/>Утверждена</span>}</span><button disabled={saving||(editing&&draft!==revision?.text)} onClick={()=>{setEditing(!editing);setSaveError('')}}>{editing?'Предпросмотр':'Редактировать'}</button></div>{revision.transcript_version!==m.transcript_version&&<div className="notice">Стенограмма изменена. Проверьте и сохраните протокол или <button onClick={()=>action(()=>api('/meetings/'+id+'/summarize','POST'),'Создаётся новый черновик')}>создайте новый черновик</button>.</div>}{editing?<div className="editor-wrap"><textarea aria-label="Текст протокола" className="document-editor" value={draft} onChange={e=>{setDraft(e.target.value);setSaveError('')}}/><small>{saving?'Сохранение…':saveError||'Изменения сохраняются автоматически через 3 секунды'}</small></div>:<Markdown text={revision.text}/>}<div className="export-bar"><label>Оформление Word<select value={wordTemplate} onChange={e=>setWordTemplate(e.target.value)}><option value="">Стандартное оформление</option>{templates.data?.filter((t:any)=>t.kind==='word'&&!t.archived).map((t:any)=><option key={t.id} value={t.id}>{t.name}</option>)}</select></label>{m.approved_version!==m.current_version?<Button disabled={saving||editing} onClick={()=>action(()=>api('/meetings/'+id+'/approve','POST',{version:m.current_version}),'Версия утверждена')}><Check size={17}/>Утвердить версию</Button>:<Button onClick={()=>action(()=>api('/meetings/'+id+'/export','POST',{version:m.current_version,template_id:wordTemplate||null}),'Word готовится. Файл появится в истории')}><Download size={17}/>Экспорт Word</Button>}</div></>:<Empty title="Готовим ваш черновик">После обработки записи здесь появятся решения, поручения и участники.</Empty>)}
  {tab==='transcript'&&(m.transcript?<div className="transcript"><div className="row between"><label className="search"><Search size={17}/><input placeholder="Поиск по репликам…" value={transcriptSearch} onChange={e=>setTranscriptSearch(e.target.value)}/></label><button onClick={()=>setTranscriptDraft(transcriptDraft?null:structuredClone(m.transcript.segments))}>{transcriptDraft?'Отменить правки':'Редактировать'}</button></div>{(transcriptDraft||m.transcript.segments).map((seg:any,i:number)=>(seg.text+' '+seg.speaker_name).toLowerCase().includes(transcriptSearch.toLowerCase())&&<div key={i} className="segment"><button className="timecode" onClick={()=>seek(seg.start_time)}>{timecode(seg.start_time)}</button><div>{transcriptDraft?<><input aria-label="Спикер" value={seg.speaker_name} onChange={e=>setTranscriptDraft(transcriptDraft.map((s:any,n:number)=>n===i?{...s,speaker_name:e.target.value,speaker_id:null}:s))}/><textarea aria-label="Реплика" value={seg.text} onChange={e=>setTranscriptDraft(transcriptDraft.map((s:any,n:number)=>n===i?{...s,text:e.target.value}:s))}/></>:<><strong>{seg.speaker_name}</strong><p>{seg.text}</p><small className="muted">Сходство голоса: {Number(seg.confidence).toFixed(2)}</small></>}</div></div>)}{transcriptDraft&&<Button onClick={()=>action(async()=>{await api('/meetings/'+id+'/transcript','PUT',{base_version:m.transcript_version,segments:transcriptDraft});setTranscriptDraft(null)},'Стенограмма сохранена')}>Сохранить стенограмму</Button>}</div>:<Empty title="Стенограмма ещё не готова"/>)}
  {tab==='results'&&<ProcessingPanel id={id} meeting={m} blocked={editing||saving||!!transcriptDraft}/>}
  {tab==='logs'&&<ProcessingPanel id={id} journal/>}
  {tab==='history'&&<div className="history"><h3>Экспортированные файлы</h3>{m.jobs.filter((j:any)=>j.kind==='export'&&j.status==='succeeded').map((j:any)=><a className="history-row" key={j.id} href={'/api/files/'+j.result.file_id}><FileText size={20}/><div>Протокол Word · версия {j.result.version}<small>{date(j.created)}</small></div><Download size={18}/></a>)}<h3>Версии протокола</h3>{m.revisions.map((r:any)=><div className="history-row" key={r.id}><span className="version-number">{r.version}</span><div><strong>{{pipeline:'Первичный черновик',user:'Правки пользователя',llm_accepted:'Принятые правки модели',regenerated:'Повторное составление',comparison:'Результат сравнения DiarizationLM'}[r.source as string]||r.source}</strong><small>{date(r.created)}</small></div><button onClick={()=>setHistoryVersion(r)}>Открыть</button></div>)}</div>}
  </section><aside className="chat-panel"><div className="chat-heading"><span className="assistant-icon"><MessageSquare size={20}/></span><div><strong>Помощник по протоколу</strong><small>Уточняйте. Обсуждайте. Редактируйте.</small></div></div><div className="chat-messages">{!m.messages.length&&<div className="chat-intro"><span className="assistant-icon large"><AudioLines size={25}/></span><h3>Давайте уточним главное</h3><p>Я помогу проверить решения и привести протокол к нужному виду.</p>{['Какие поручения и сроки обсуждались?','Сократи протокол, сохранив решения','Проверь, всем ли задачам назначены ответственные'].map(x=><button key={x} disabled={chatBusy} onClick={()=>setChatText(x)}>{x}<ArrowUpRight size={14}/></button>)}</div>}{m.messages.map((msg:any)=><div className={'message '+msg.role} key={msg.id}><small>{msg.role==='user'?'Вы':'Помощник'} · {new Date(msg.created*1000).toLocaleTimeString('ru-RU',{hour:'2-digit',minute:'2-digit'})}</small><p>{msg.text}</p>{msg.details.citations?.length>0&&<div className="citations">{msg.details.citations.map((i:number)=><button key={i} onClick={()=>{setTab('transcript');seek(m.transcript.segments[i]?.start_time||0)}}>↗ {timecode(m.transcript.segments[i]?.start_time||0)}</button>)}</div>}{msg.proposal&&<details><summary>Предложенные изменения</summary><Markdown text={msg.proposal}/><Button disabled={msg.base_version!==m.current_version||editing} onClick={()=>action(()=>api('/meetings/'+id+'/revisions','POST',{text:msg.proposal,base_version:m.current_version,message_id:msg.id}),'Правки применены')}>Применить к протоколу</Button>{msg.base_version!==m.current_version&&<small>Предложение относится к предыдущей версии</small>}</details>}</div>)}{chatBusy&&<div className="thinking"><i/><i/><i/>Модель готовит ответ</div>}</div><MeetingChatComposer id={id} templates={templates.data||[]} text={chatText} setText={setChatText} busy={chatBusy} hasDraft={!!revision}/></aside></div><Modal title={'Версия '+historyVersion?.version} open={!!historyVersion} onClose={()=>setHistoryVersion(null)}>{historyVersion&&<><Markdown text={historyVersion.text}/><Button disabled={historyVersion.version===m.current_version} onClick={()=>action(async()=>{await api('/meetings/'+id+'/revisions','POST',{text:historyVersion.text,base_version:m.current_version});setHistoryVersion(null)},'Создана новая версия из выбранной')}>Восстановить как новую версию</Button></>}</Modal></>
}

function Templates({action}:{action:Action}){const query=useData('/templates');const [open,setOpen]=useState(false);const [kind,setKind]=useState('content');const qc=useQueryClient();return <><PageTitle title="Шаблоны" subtitle="Единая структура содержания и привычное оформление документов."><Button onClick={()=>setOpen(true)}><Plus size={18}/>Добавить шаблон</Button></PageTitle><div className="notice">Шаблон содержания помогает модели подготовить текст. Word-шаблон определяет оформление файла при экспорте.</div><QueryError query={query}/><div className="cards-grid">{query.data?.map((t:any)=><div className="template-card" key={t.id}><span className={'stat-icon '+(t.kind==='word'?'mint':'lilac')}><FileText/></span><span className="badge">{t.kind==='word'?'Word':'Содержание'} {t.archived?'· Архив':''}</span><h3>{t.name}</h3><p>{t.description||'Без описания'}</p><small>{t.shared?'Общий шаблон':'Личный шаблон'}</small><details><summary>Просмотр</summary><p className="template-preview">{t.text}</p></details><button onClick={()=>action(()=>api('/templates/'+t.id,'PATCH',{active:t.archived}),t.archived?'Восстановлено':'Архивировано')}>{t.archived?'Восстановить':'В архив'}</button></div>)}{!query.data?.length&&<Empty title="Сохраните удобный формат">Загрузите пример протокола или опишите требования к содержанию.</Empty>}</div><Modal title="Новый шаблон" open={open} onClose={()=>setOpen(false)}><Form submit={async data=>{data.set('kind',kind);data.set('shared',String(data.has('shared')));if(!(data.get('file') as File)?.size)data.delete('file');await api('/templates','POST',data);setOpen(false);qc.invalidateQueries()}}><Field label="Название" name="name" required/><label>Тип<select value={kind} onChange={e=>setKind(e.target.value)}><option value="content">Содержание для чата</option><option value="word">Оформление Word</option></select></label><label>Описание<textarea name="description"/></label>{kind==='content'?<label>Требования к результату<textarea name="text_value" placeholder="Разделы: Слушали, Решили, Поручения. Краткий деловой стиль…"/></label>:<p className="muted">Поддерживаются простые поля: {'{{ meeting_title }}'}, {'{{ meeting_date }}'}, {'{{ meeting_number }}'}, {'{{ protocol_text }}'}, {'{{ participants }}'}, {'{{ secretary_name }}'}, {'{{ location }}'}, {'{{ transcript_text }}'}. Условия и выражения не допускаются.</p>}<label>Загрузить {kind==='word'?'DOCX с полями':'пример DOCX или текст TXT/MD'}<input name="file" type="file" accept={kind==='word'?'.docx':'.docx,.txt,.md'} required={kind==='word'}/></label><label className="checkbox"><input name="shared" type="checkbox"/>Разрешить всем пользователям использовать шаблон</label></Form></Modal></>}

function Admin({action}:{action:Action}) {
  const users=useData('/admin/users');
  const [offset,setOffset]=useState(0);
  const audit=useData('/admin/audit?offset='+offset);
  const status=useData('/admin/status');
  const [tab,setTab]=useState('users');
  const [passwordUser,setPasswordUser]=useState<any>(null);
  const [notice,setNotice]=useState('');
  return <>
    <PageTitle title="Администрирование" subtitle="Пользователи, пароли, журнал действий и состояние приложения."/>
    {notice&&<div className="notice" role="status">{notice}</div>}
    <div className="tabs">{[['users','Пользователи'],['audit','Журнал действий'],['status','Система'],['logs','Журналы обработки']].map(([id,label])=><button key={id} onClick={()=>setTab(id)} className={tab===id?'active':''}>{label}</button>)}</div>
    <QueryError query={users}/>
    {tab==='users'&&<div className="table-card"><table>
      <thead><tr><th>ПОЛЬЗОВАТЕЛЬ</th><th>РОЛЬ</th><th>СОСТОЯНИЕ</th><th>ДЕЙСТВИЯ</th></tr></thead>
      <tbody>{users.data?.map((u:any)=><tr key={u.id}>
        <td><strong>{u.name}</strong><small>{u.email}</small></td>
        <td><select aria-label={'Роль '+u.name} value={u.role} onChange={e=>{
          const role=e.target.value;
          if(confirm('Изменить роль пользователя? Его активные сессии будут завершены.'))
            action(()=>api('/admin/users/'+u.id,'PATCH',{active:u.active,role}),'Роль изменена');
        }}><option value="user">Пользователь</option><option value="admin">Admin</option></select></td>
        <td><span className={'badge '+(u.active?'active':'blocked')}><i/>{u.active?'Активен':'Заблокирован'}</span></td>
        <td><div className="row wrap">
          <button onClick={()=>{setNotice('');setPasswordUser(u)}}>Изменить пароль</button>
          <button className={u.active?'danger-text':''} onClick={()=>{
            if(confirm(u.active?'Заблокировать пользователя?':'Разблокировать пользователя?'))
              action(()=>api('/admin/users/'+u.id,'PATCH',{active:!u.active,role:u.role}),'Доступ изменён');
          }}>{u.active?'Заблокировать':'Разблокировать'}</button>
        </div></td>
      </tr>)}</tbody>
    </table></div>}
    {tab==='audit'&&<>
      <div className="table-card"><table>
        <thead><tr><th>ВРЕМЯ</th><th>ПОЛЬЗОВАТЕЛЬ</th><th>ДЕЙСТВИЕ</th><th>ОБЪЕКТ</th></tr></thead>
        <tbody>{audit.data?.map((a:any)=><tr key={a.id}>
          <td>{date(a.created)}</td><td>{users.data?.find((u:any)=>u.id===a.user_id)?.email||'Система'}</td>
          <td>{a.action}<details><summary>Детали</summary><pre>{JSON.stringify(a.details,null,2)}</pre></details></td>
          <td className="mono">{a.object_id||'—'}</td>
        </tr>)}</tbody>
      </table></div>
      <div className="pagination"><Button secondary disabled={!offset} onClick={()=>setOffset(Math.max(0,offset-100))}>Назад</Button><Button secondary disabled={(audit.data?.length||0)<100} onClick={()=>setOffset(offset+100)}>Далее</Button></div>
    </>}
    {tab==='logs'&&<AdminLogs/>}
    {tab==='status'&&<>
      <ProcessingDefaults/>
      <QueryError query={status}/>
      <div className="card"><h3>Подключения</h3>
        <p>База данных: {status.data?.database}</p><p>Redis: {status.data?.redis}</p>
        <p>Ollama: {Array.isArray(status.data?.ollama)?status.data.ollama.join(', '):status.data?.ollama}</p>
        <p>Файлы: {((status.data?.storage_bytes||0)/1048576).toFixed(1)} МБ</p>
        <Button secondary onClick={()=>status.refetch()}>Обновить</Button>
      </div>
      <div className="table-card"><table>
        <thead><tr><th>ЗАДАНИЕ</th><th>СТАТУС</th><th>СОЗДАНО</th><th/></tr></thead>
        <tbody>{status.data?.jobs.map((j:any)=><tr key={j.id}>
          <td>{labels[j.kind]||j.kind}<small className="mono">{j.id}</small></td>
          <td><Badge value={j.status}/>{j.error&&<small>{j.error}</small>}</td><td>{date(j.created)}</td>
          <td>{['pending','queued','running'].includes(j.status)?<button onClick={()=>action(()=>api('/jobs/'+j.id+'/cancel','POST'),'Отмена запрошена')}>Отменить</button>:
            j.status==='failed'?<button onClick={()=>action(()=>api('/jobs/'+j.id+'/retry','POST'),'Повтор запрошен')}>Повторить</button>:null}</td>
        </tr>)}</tbody>
      </table></div>
    </>}
    <Modal title="Изменить пароль пользователя" open={!!passwordUser} onClose={()=>setPasswordUser(null)}>
      {passwordUser&&<Form button="Установить новый пароль" submit={async data=>{
        const password=field(data,'password');
        if(password!==field(data,'password_confirm')) throw new Error('Пароли не совпадают');
        await api('/admin/users/'+passwordUser.id+'/password','POST',{password});
        setPasswordUser(null);
        setNotice('Пароль изменён. Все сессии пользователя завершены. Передайте новый пароль пользователю лично.');
      }}>
        <p><strong>{passwordUser.name}</strong><br/>{passwordUser.email}</p>
        <Field label="Новый пароль" name="password" type="password" required/>
        <Field label="Повторите новый пароль" name="password_confirm" type="password" required/>
        <small className="muted">От 8 символов и хотя бы одна латинская буква. Все сессии этой учётной записи будут завершены; это относится и к вашему аккаунту, если вы меняете собственный пароль.</small>
      </Form>}
    </Modal>
  </>
}


createRoot(document.getElementById('root')!).render(<React.StrictMode><QueryClientProvider client={client}><App/></QueryClientProvider></React.StrictMode>);
