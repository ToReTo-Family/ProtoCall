import {useState} from 'react';
import {useQuery, useQueryClient} from '@tanstack/react-query';
import {api, date, labels} from './api';
import {Badge, Button} from './ui';

function Journal({path}:{path:string}){
  const [offset,setOffset]=useState(0);const query=useQuery({queryKey:[path,offset],queryFn:()=>api(path+(path.includes('?')?'&':'?')+'offset='+offset),refetchInterval:5000});
  return <><p className="muted">Обновляется каждые 5 секунд. Подробности связаны с кодом запуска и задания.</p>{query.error&&<p className="error">{query.error.message}</p>}<div className="processing-journal">{query.data?.map((e:any)=><div className="journal-row" key={e.id}><small>{date(e.created)} · {e.level}</small><strong>{labels[e.stage]||e.stage} — {e.message}</strong><small className="mono">{e.run_id||e.details?.request_id||e.job_id}</small><details><summary>Подробности</summary><pre>{JSON.stringify(e.details,null,2)}</pre></details></div>)}{query.data?.length===0&&<p>Событий пока нет.</p>}</div><div className="pagination"><Button secondary disabled={!offset} onClick={()=>setOffset(Math.max(0,offset-100))}>Назад</Button><Button secondary disabled={(query.data?.length||0)<100} onClick={()=>setOffset(offset+100)}>Далее</Button></div></>
}

const seconds=(v:any)=>typeof v==='number'?v.toFixed(2)+' с':'—';
export function ProcessingPanel({id,journal=false,meeting,blocked=false}:{id:string,journal?:boolean,meeting?:any,blocked?:boolean}){
  const query=useQuery({queryKey:['/meetings/'+id+'/runs'],queryFn:()=>api('/meetings/'+id+'/runs'),refetchInterval:5000});const [chosen,setChosen]=useState('');
  if(journal)return <Journal path={'/meetings/'+id+'/logs'}/>;
  const runs=query.data||[];const run=runs.find((r:any)=>r.run_id===chosen)||runs.find((r:any)=>r.kind==='pipeline')||runs[0];
  const link=(name:string)=>'/api/meetings/'+id+'/runs/'+run.run_id+'/'+name;
  return <div className="run-results"><p className="notice">Отчёт сохраняется после каждой попытки, включая ошибку и отмену. Результаты доступны здесь и во вкладке «История и файлы»; этапы — в журнале обработки.</p>{query.error&&<p className="error">{query.error.message}</p>}
    {runs.length?<><label>Запуск<select value={run.run_id} onChange={e=>setChosen(e.target.value)}>{runs.map((r:any)=><option key={r.run_id} value={r.run_id}>{date(r.started_at)} · {r.comparison?'Сравнение':labels[r.kind]||r.kind} · попытка {r.attempt} · {labels[r.status]||r.status}</option>)}</select></label><p className="mono">{run.run_id}</p><Badge value={run.status}/>{run.error&&<p className="error">{run.error}</p>}
      {run.completed_with_warning&&<p className="notice" role="status">Уточнение DiarizationLM не выполнено. Протокол сформирован по исходной разметке. Причина: {({model_unavailable:'модель недоступна',invalid_output:'ответ или входные данные не прошли проверку',timeout:'превышено время ожидания',dependency_unavailable:'не установлена зависимость',provider_error:'ошибка обращения к модели'} as Record<string,string>)[run.refinement?.reason_code]||run.refinement?.type||'см. диагностику'}. Подробности и ответ модели, если он получен, доступны в файлах диагностики ниже.</p>}
      {run.kind==='pipeline'&&<><h3>DiarizationLM</h3><p>{run.diarization_lm_enabled?'Включено для этого запуска':'Отключено для этого запуска'} · {labels[run.refinement?.status]||'Нет завершённого этапа'}</p>{run.refinement?.model&&<p className="muted">Модель: {run.refinement.model}</p>}<p>Изменено назначение спикера: {run.refinement?.changed_words??'—'} слов.</p>{run.baseline_run&&<p className="mono">Исходный запуск: {run.baseline_run}</p>}
        {meeting&&<RunComparison key={run.run_id} id={id} run={run} meeting={meeting} blocked={blocked}/>}</>}
      <div className="table-card"><table><tbody>{[['Ожидание с момента постановки задания',seconds(run.queue_seconds)],['Время обработки',seconds(run.processing_seconds)],['Длительность записи',seconds(run.audio_seconds)],['Время обработки / длительность аудио',run.real_time_factor?.toFixed(3)??'—'],['Речь без двойного подсчёта пересечений',seconds(run.speech_seconds)],['Доля речи',run.speech_fraction==null?'—':(run.speech_fraction*100).toFixed(1)+'%'],['Сегментов',run.segments??'—'],['Слов',run.words??'—'],['Спикеров: всего / известных / неизвестных',run.speaker_counts?`${run.speaker_counts.detected} / ${run.speaker_counts.known} / ${run.speaker_counts.unknown}`:'—'],['Порог сходства голоса',run.speaker_threshold??'—']].map(([label,value])=><tr key={label}><th>{label}</th><td>{value}</td></tr>)}</tbody></table></div>
      <h3>Этапы</h3>{Object.entries(run.stages).map(([name,value]:[string,any])=><div className="row between journal-row" key={name}><span>{labels[name]||name} · {labels[value.status]||value.status}</span><span>{seconds(value.seconds)} {value.type}</span></div>)}
      {!!run.identities?.length&&<><h3>Идентификация спикеров</h3><p className="muted">Сходство голоса — оценка модели, а не вероятность правильного ответа.</p>{run.identities.map((s:any)=><p key={s.speaker_label}>{s.speaker_label} → {s.speaker_name} · сходство {s.similarity.toFixed(3)}</p>)}</>}
      <h3>Запросы к LLM</h3>{run.llm_calls?.length?run.llm_calls.map((c:any,i:number)=><p key={i}>{c.model} · {seconds(c.seconds)} · {c.status==='ok'?'Завершён':'Ошибка'} · токенов на входе: {c.prompt_eval_count??'нет данных'}, на выходе: {c.eval_count??'нет данных'}</p>):<p className="muted">Нет зарегистрированных запросов.</p>}
      <p className="notice">WER, CER, DER и точность идентификации: нет эталонной разметки. Эти метрики не вычисляются из оценок сходства и времени обработки.</p>
      <h3>Скачать результаты</h3><div className="row wrap">{['report.json','journal.json',...run.artifacts].map((name:string)=><a className="chip" href={link(name)} key={name}>{({"report.json":"Отчёт и метрики","journal.json":"Журнал запуска","protocol.json":"Полный результат","transcript.json":"Итоговая стенограмма","transcript_before_refinement.json":"Стенограмма до уточнения","diarization_lm_error.json":"Причина ошибки уточнения","summary.json":"Протокол","asr.json":"Результат ASR","diarization.json":"Диаризация","identities.json":"Спикеры"} as Record<string,string>)[name]||name}</a>)}</div><details><summary>Модели и версии</summary><pre>{JSON.stringify(run.models,null,2)}</pre></details><small className="muted">Постоянный том app_data · runs/{id}/{run.run_id}/</small>
    </>:<p>Отчётов пока нет. После завершения первой попытки здесь появятся показатели и ссылки на файлы. Текущее состояние доступно в журнале обработки.</p>}
  </div>
}

function RunComparison({id,run,meeting,blocked}:{id:string,run:any,meeting:any,blocked:boolean}){
  const qc=useQueryClient();const [enabled,setEnabled]=useState(meeting.processing_options?.diarization_lm_enabled??run.diarization_lm_enabled??true);
  const [show,setShow]=useState(false);const [busy,setBusy]=useState(false);const [error,setError]=useState('');const [notice,setNotice]=useState('');
  const active=meeting.jobs.some((j:any)=>['pipeline','summarize'].includes(j.kind)&&['pending','queued','running'].includes(j.status));
  const preview=useQuery({queryKey:['/meetings/'+id+'/runs/'+run.run_id+'/preview'],queryFn:()=>api('/meetings/'+id+'/runs/'+run.run_id+'/preview'),enabled:show});
  const request=async(fn:()=>Promise<unknown>,message:string)=>{setBusy(true);setError('');try{await fn();setNotice(message);await qc.invalidateQueries()}catch(e){setError(e instanceof Error?e.message:'Не удалось выполнить действие')}finally{setBusy(false)}};
  const baseline=run.artifacts.includes('transcript_before_refinement.json');
  const showWords=(rows:any[],opposite:any[])=>rows.map((item:any,i:number)=><span key={i} className={item.label!==opposite[i]?.label?'word-changed':''} title={item.speaker}>{(i===0||item.label!==rows[i-1].label)&&<strong className="word-speaker">{item.speaker}: </strong>}{item.word} </span>);
  return <div className="comparison-controls">
    <label className="checkbox"><input type="checkbox" checked={enabled} onChange={e=>setEnabled(e.target.checked)}/>Уточнять разметку спикеров с помощью DiarizationLM</label>
    <p className="muted">Настройка применяется к следующему запуску. Сравнение использует исходную стенограмму и настройки моделей выбранного запуска; распознавание аудио повторяться не будет. Результат сохранится отдельно.</p>
    <div className="row wrap"><Button secondary disabled={busy} onClick={()=>request(()=>api('/meetings/'+id+'/processing-options','PATCH',{diarization_lm_enabled:enabled}),'Настройка следующего запуска сохранена')}>Сохранить настройку</Button>
      <Button secondary disabled={busy||active||!baseline} onClick={()=>request(()=>api('/meetings/'+id+'/compare','POST',{source_run:run.run_id,diarization_lm_enabled:enabled}),'Сравнение поставлено в очередь. Выберите новый запуск после завершения.')}>Обработать {enabled?'с DiarizationLM':'без DiarizationLM'}</Button>
      {run.artifacts.includes('protocol.json')&&<Button secondary onClick={()=>setShow(!show)}>{show?'Скрыть сравнение':'Стенограмма до / после и протокол'}</Button>}
    </div>
    {!baseline&&<p className="muted">У этого запуска нет исходной стенограммы для сравнения.</p>}
    {notice&&<p className="notice" role="status">{notice}</p>}{error&&<p className="error" role="alert">{error}</p>}
    {show&&<>{preview.error&&<p className="error">{preview.error.message}</p>}{preview.isLoading&&<p>Загрузка сравнения…</p>}{preview.data&&<>
      <p className="muted">Выделены слова, которым назначен другой спикер. Наведите указатель на слово, чтобы увидеть имя.</p>
      <div className="transcript-comparison"><section><h4>До уточнения</h4><p>{showWords(preview.data.before,preview.data.after)}</p></section><section><h4>После уточнения</h4><p>{showWords(preview.data.after,preview.data.before)}</p></section></div>
      <h4>Протокол этого запуска</h4><div className="comparison-protocol">{preview.data.protocol}</div>
      {preview.data.can_apply&&<><p className="notice">Применение создаст новые версии стенограммы и протокола и снимет утверждение. Предыдущие версии сохранятся в истории. Перед применением завершите редактирование текущего документа.</p><Button disabled={busy||active||blocked} onClick={()=>{if(confirm('Применить результат сравнения как новую версию стенограммы и протокола?'))request(()=>api('/meetings/'+id+'/runs/'+run.run_id+'/apply','POST',{base_version:meeting.current_version,transcript_version:meeting.transcript_version}),'Результат применён. Проверьте и утвердите новую версию.')}}>Применить результат</Button></>}
    </>}</>}
  </div>;
}

export function ProcessingDefaults(){
  const query=useQuery({queryKey:['/processing-options'],queryFn:()=>api('/processing-options')});const qc=useQueryClient();const [busy,setBusy]=useState(false);const [error,setError]=useState('');
  return <div className="card"><h3>Обработка новых совещаний</h3>{query.error&&<p className="error">{query.error.message}</p>}<label className="checkbox"><input type="checkbox" disabled={busy||!query.data} checked={query.data?.diarization_lm_enabled??false} onChange={async e=>{const enabled=e.target.checked;setBusy(true);setError('');try{await api('/admin/processing-options','PATCH',{diarization_lm_enabled:enabled});await qc.invalidateQueries({queryKey:['/processing-options']})}catch(e){setError(e instanceof Error?e.message:'Не удалось сохранить настройку')}finally{setBusy(false)}}}/>Включать DiarizationLM по умолчанию</label><p className="muted">Для новых совещаний. Пользователь может изменить выбор при загрузке записи. Уже поставленные задания сохраняют свои настройки.</p>{error&&<p className="error" role="alert">{error}</p>}</div>;
}

export function AdminLogs(){
  const [filters,setFilters]=useState<Record<string,string>>({});const query=new URLSearchParams();
  for(const [key,value] of Object.entries(filters)){if(value)query.set(key,['since','until'].includes(key)?String(new Date(value).getTime()/1000):value)}
  return <><div className="form-grid">{[['level','Уровень'],['meeting_id','Код совещания'],['job_id','Код задания'],['stage','Этап'],['user_id','Код пользователя'],['since','С даты'],['until','По дату']].map(([key,label])=><label key={key}>{label}{key==='level'?<select value={filters[key]||''} onChange={e=>setFilters({...filters,[key]:e.target.value})}><option value="">Все</option>{['INFO','WARNING','ERROR'].map(v=><option key={v}>{v}</option>)}</select>:<input type={['since','until'].includes(key)?'datetime-local':'text'} value={filters[key]||''} onChange={e=>setFilters({...filters,[key]:e.target.value})}/>}</label>)}</div><Journal key={query.toString()} path={'/admin/logs?'+query.toString()}/></>
}
