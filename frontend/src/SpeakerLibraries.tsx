import {useState} from 'react';
import {useQuery, useQueryClient} from '@tanstack/react-query';
import {ArrowLeft, ArrowUpRight, Plus, Users} from 'lucide-react';
import {api, labels} from './api';
import {Button, Empty, Field, Form, Modal} from './ui';

type Action=(fn:()=>Promise<unknown>,message?:string)=>Promise<void>;
const field=(data:FormData,key:string)=>String(data.get(key)||'');

function SpeakerCard({speaker,edit,action}:{speaker:any,edit:()=>void,action:Action}){
  return <div className="speaker-card">
    <div className="row between"><div className="row"><span className="avatar">{speaker.name[0]}</span><div><strong>{speaker.name}</strong><small>{speaker.position||'Должность не указана'} · {speaker.employee_id}{speaker.shared?' · Общий справочник':''}{speaker.archived?' · Архив':''}</small></div></div>{speaker.can_edit&&<button onClick={edit}>Изменить</button>}</div>
    <p className="muted">{speaker.department} {speaker.note}</p>
    <div className="samples">{speaker.samples.filter((s:any)=>s.status!=='deleted').map((sample:any)=><div key={sample.id} className="sample">
      <audio controls preload="none" src={'/api/files/'+sample.file_id}/><small>{Math.round(sample.duration)} сек. · {labels[sample.status]||sample.status}</small>
      {speaker.can_edit&&<><button onClick={()=>action(()=>api('/samples/'+sample.id,'PATCH',{active:!sample.active}),sample.active?'Образец отключён':'Образец включён')}>{sample.active?'Отключить':'Включить'}</button><button className="danger-text" onClick={()=>{if(confirm('Удалить голосовой образец?'))action(()=>api('/samples/'+sample.id,'DELETE'),'Образец удалён')}}>Удалить</button></>}
    </div>)}</div>
    <div className="row between wrap"><small className="muted">{speaker.samples.reduce((sum:number,s:any)=>sum+(s.active&&s.status==='ready'?s.duration:0),0)>=90?'Достаточно материала для начальной проверки':'Рекомендуется от 90 секунд чистой речи'}</small>
      {speaker.can_edit&&<label className="upload-button"><Plus size={15}/>Голосовые образцы<input type="file" multiple accept=".wav,.mp3,.m4a,.flac,.ogg,.mp4,.webm" onChange={e=>{const files=Array.from(e.target.files||[]);e.target.value='';if(files.length)action(async()=>{for(const file of files){const data=new FormData();data.append('file',file);await api('/speakers/'+speaker.id+'/samples','POST',data)}},'Образцы поставлены на подготовку')}}/></label>}
    </div>
    {speaker.shared&&!speaker.can_edit&&<small className="muted">Карточку и образцы изменяет автор или администратор.</small>}
  </div>
}

export function Libraries({selected,navigate,action}:{selected:string,navigate:(p:string,id?:string)=>void,action:Action}){
  const shared=selected==='shared';const libraryId=shared?'':selected;
  const list=useQuery({queryKey:['/libraries'],queryFn:()=>api('/libraries')});
  const catalog=useQuery({queryKey:['/speakers'],queryFn:()=>api('/speakers'),refetchInterval:q=>q.state.data?.some((s:any)=>s.samples.some((x:any)=>x.status==='queued'))?3000:false});
  const detail=useQuery({queryKey:['/libraries/'+libraryId],queryFn:()=>api('/libraries/'+libraryId),enabled:!!libraryId,refetchInterval:q=>q.state.data?.speakers.some((s:any)=>s.samples.some((x:any)=>x.status==='queued'))?3000:false});
  const [modal,setModal]=useState('');const [edit,setEdit]=useState<any>(null);const [chosen,setChosen]=useState<string[]>([]);const [search,setSearch]=useState('');const qc=useQueryClient();const library=detail.data;
  const finish=async()=>{setModal('');setEdit(null);await qc.invalidateQueries()};
  const open=(kind:string,item:any=null)=>{setEdit(item);setModal(kind)};
  const error=list.error||catalog.error||detail.error;
  if(libraryId&&!library)return <p role={error?'alert':undefined}>{error instanceof Error?error.message:'Загрузка базы…'}</p>;
  const speakers=shared?(catalog.data||[]):(library?.speakers||[]);
  const choices=[...new Map<string,any>([...(library?.speakers||[]),...(catalog.data||[])].map((s:any)=>[s.id,s] as [string,any])).values()];
  const visible=speakers.filter((s:any)=>(s.name+' '+s.employee_id+' '+s.department).toLowerCase().includes(search.toLowerCase()));
  return <>
    {selected&&<button className="back" onClick={()=>navigate('libraries')}><ArrowLeft size={16}/>Все базы</button>}
    <div className="page-title"><div><h1>{shared?'Общая база спикеров':library?.name||'Базы спикеров'}</h1><p>{shared?'Единый справочник и голосовые образцы для всех пользователей.':library?.description||'Выбирайте участников из общего справочника или добавляйте в свою базу.'}</p></div><Button onClick={()=>open(selected?'speaker':'library')}><Plus size={18}/>{selected?'Добавить спикера':'Создать базу'}</Button></div>
    {error&&<p className="error" role="alert">{error instanceof Error?error.message:'Не удалось загрузить данные'}</p>}
    {!selected?<div className="cards-grid">
      <button className="library-card shared-library" onClick={()=>navigate('libraries','shared')}><span className="stat-icon mint"><Users/></span><h3>Общая база спикеров</h3><p>Добавляйте сотрудников и образцы один раз, затем выбирайте их в базах и пресетах.</p><span className="card-link">Открыть справочник <ArrowUpRight size={16}/></span></button>
      {list.data?.map((l:any)=><button className="library-card" key={l.id} onClick={()=>navigate('libraries',l.id)}><span className="stat-icon lilac"><Users/></span>{l.archived&&<span className="badge">Архив</span>}<h3>{l.name}</h3><p>{l.description||'База участников совещаний'}</p><span className="card-link">Открыть базу <ArrowUpRight size={16}/></span></button>)}
    </div>:<>
      {shared?<div className="notice">Все пользователи могут выбирать спикеров и слушать образцы. Каждый редактирует свои карточки; администратор — любые. Изменения общего спикера используются во всех подключённых базах. Уже созданные совещания сохраняют свой снимок участников.</div>:<>
        <div className="row wrap toolbar">
          <Button secondary onClick={()=>{setChosen([]);open('catalog')}}>Выбрать из общей базы</Button>
          <Button secondary onClick={()=>open('library',library)}>Настройки базы</Button>
          <Button secondary onClick={()=>open('grant')}>Предоставить доступ</Button>
          <Button secondary onClick={()=>{setChosen([]);open('preset')}}>Создать пресет</Button>
          <Button secondary onClick={()=>open('import')}>Импорт справочника</Button>
          <Button secondary onClick={()=>action(async()=>{const data=await api('/libraries/'+selected+'/export');const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));const a=document.createElement('a');a.href=url;a.download='speakers.json';a.click();URL.revokeObjectURL(url)},'Справочник выгружен')}>Экспорт JSON</Button>
        </div>
        <h2 className="section-title">Пресеты участников</h2><div className="presets">{library.presets.map((p:any)=><div className="preset-card" key={p.id}><div className="row between"><strong>{p.name}</strong><span className="muted">v{p.version}</span></div><p>{p.description||'Состав участников'}</p><small>{p.speaker_ids.length} спикеров {p.archived?'· Архив':''}</small><div className="row"><button onClick={()=>{setChosen(p.speaker_ids);open('preset',p)}}>Изменить</button><button onClick={()=>{setChosen(p.speaker_ids);open('preset',{...p,id:null,name:p.name+' — копия'})}}>Копия</button></div></div>)}{!library.presets.length&&<p className="muted">Создайте пресет и выберите участников из своей или общей базы.</p>}</div>
      </>}
      <div className="section-heading"><h2>Спикеры <span className="count">{speakers.length}</span></h2><label className="search"><input aria-label="Поиск спикеров" placeholder="ФИО, табельный номер…" value={search} onChange={e=>setSearch(e.target.value)}/></label></div>
      <div className="speaker-list">{visible.map((speaker:any)=><SpeakerCard key={speaker.id} speaker={speaker} edit={()=>open('speaker',speaker)} action={action}/>)}</div>
      {!visible.length&&<Empty title={search?'Спикеры не найдены':'Добавьте первого спикера'}>Создайте карточку и загрузите голосовые образцы.</Empty>}
    </>}
    <Modal title={{library:edit?'Настройки базы':'Новая база',speaker:edit?'Карточка спикера':shared?'Новый общий спикер':'Новый спикер',preset:edit?.id?'Изменить пресет':'Новый пресет',catalog:'Выбрать из общей базы',grant:'Доступ к базе',import:'Импорт справочника'}[modal]||''} open={!!modal} onClose={()=>setModal('')}>
      {modal==='library'&&<Form submit={async data=>{await api('/libraries'+(edit?'/'+edit.id:''),edit?'PATCH':'POST',{name:field(data,'name'),description:field(data,'description'),archived:data.has('archived')});await finish()}}><Field label="Название" name="name" value={edit?.name} required/><label>Описание<textarea name="description" defaultValue={edit?.description}/></label>{edit&&<label className="checkbox"><input type="checkbox" name="archived" defaultChecked={edit.archived}/>Архивировать базу</label>}</Form>}
      {modal==='speaker'&&<Form submit={async data=>{await api(edit?'/speakers/'+edit.id:shared?'/speakers':'/libraries/'+selected+'/speakers',edit?'PATCH':'POST',{employee_id:field(data,'employee_id'),name:field(data,'name'),position:field(data,'position'),department:field(data,'department'),note:field(data,'note'),archived:data.has('archived')});await finish()}}><Field label="ФИО" name="name" value={edit?.name} required/><Field label="Табельный номер" name="employee_id" value={edit?.employee_id} required/><Field label="Должность" name="position" value={edit?.position}/><Field label="Подразделение" name="department" value={edit?.department}/><label>Примечание<textarea name="note" defaultValue={edit?.note}/></label><p className="muted">После сохранения добавьте один или несколько голосовых образцов в карточке.</p>{edit&&<label className="checkbox"><input type="checkbox" name="archived" defaultChecked={edit.archived}/>Архивировать спикера</label>}</Form>}
      {modal==='catalog'&&<Form button="Добавить в базу" submit={async()=>{if(!chosen.length)throw new Error('Выберите хотя бы одного спикера');await api('/libraries/'+selected+'/catalog-speakers','POST',{speaker_ids:chosen});await finish()}}><p>Карточки и голосовые образцы будут подключены к базе без копирования файлов.</p><div className="checklist">{catalog.data?.filter((s:any)=>!s.archived&&!speakers.some((x:any)=>x.id===s.id)).map((s:any)=><label className="checkbox" key={s.id}><input type="checkbox" checked={chosen.includes(s.id)} onChange={e=>setChosen(e.target.checked?[...chosen,s.id]:chosen.filter(x=>x!==s.id))}/>{s.name} · {s.employee_id}</label>)}</div></Form>}
      {modal==='preset'&&<Form submit={async data=>{await api(edit?.id?'/presets/'+edit.id:'/libraries/'+selected+'/presets',edit?.id?'PATCH':'POST',{name:field(data,'name'),description:field(data,'description'),speaker_ids:chosen,archived:data.has('archived'),base_version:edit?.version||null});await finish()}}><Field label="Название" name="name" value={edit?.name} required/><label>Описание<textarea name="description" defaultValue={edit?.description}/></label><p className="muted">Можно сразу выбрать участников из общего справочника: они также появятся в этой базе.</p><div className="checklist">{choices.filter((s:any)=>!s.archived||chosen.includes(s.id)).map((s:any)=><label key={s.id} className="checkbox"><input type="checkbox" checked={chosen.includes(s.id)} onChange={e=>setChosen(e.target.checked?[...chosen,s.id]:chosen.filter(x=>x!==s.id))}/>{s.name} · {s.employee_id}{s.shared?' · Общий':s.archived?' · Архив':''}</label>)}</div>{edit?.id&&<label className="checkbox"><input type="checkbox" name="archived" defaultChecked={edit.archived}/>Архивировать пресет</label>}</Form>}
      {modal==='grant'&&<Form submit={async data=>{await api('/libraries/'+selected+'/grants','POST',{email:field(data,'email'),permission:field(data,'permission')});await finish()}}><Field label="Email зарегистрированного пользователя" name="email" type="email" required/><label>Разрешение<select name="permission"><option value="read">Просмотр и использование</option><option value="write">Редактирование</option><option value="remove">Отозвать доступ</option></select></label></Form>}
      {modal==='import'&&<Form button="Импортировать" submit={async data=>{const json=JSON.parse(await(data.get('file') as File).text());const rows=Array.isArray(json)?json:json.speakers;await api('/libraries/'+selected+'/import','POST',rows.map((s:any)=>({employee_id:s.employee_id,name:s.name,position:s.position||'',department:s.department||'',note:s.note||'',archived:false})));await finish()}}><p>JSON переносит ФИО, должности и подразделения. Голосовые образцы добавляются отдельно.</p><input name="file" type="file" accept=".json" required/></Form>}
    </Modal>
  </>
}
