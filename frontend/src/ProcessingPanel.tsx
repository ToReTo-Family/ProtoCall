import {useState} from 'react';
import {useQuery} from '@tanstack/react-query';
import {api, date, labels} from './api';
import {Badge, Button} from './ui';

function Journal({path}:{path:string}){
  const [offset,setOffset]=useState(0);const query=useQuery({queryKey:[path,offset],queryFn:()=>api(path+(path.includes('?')?'&':'?')+'offset='+offset),refetchInterval:5000});
  return <><p className="muted">Обновляется каждые 5 секунд. Подробности связаны с кодом запуска и задания.</p>{query.error&&<p className="error">{query.error.message}</p>}<div className="processing-journal">{query.data?.map((e:any)=><div className="journal-row" key={e.id}><small>{date(e.created)} · {e.level}</small><strong>{labels[e.stage]||e.stage} — {e.message}</strong><small className="mono">{e.run_id||e.details?.request_id||e.job_id}</small><details><summary>Подробности</summary><pre>{JSON.stringify(e.details,null,2)}</pre></details></div>)}{query.data?.length===0&&<p>Событий пока нет.</p>}</div><div className="pagination"><Button secondary disabled={!offset} onClick={()=>setOffset(Math.max(0,offset-100))}>Назад</Button><Button secondary disabled={(query.data?.length||0)<100} onClick={()=>setOffset(offset+100)}>Далее</Button></div></>
}

const seconds=(v:any)=>typeof v==='number'?v.toFixed(2)+' с':'—';
export function ProcessingPanel({id,journal=false}:{id:string,journal?:boolean}){
  const query=useQuery({queryKey:['/meetings/'+id+'/runs'],queryFn:()=>api('/meetings/'+id+'/runs'),refetchInterval:5000});const [chosen,setChosen]=useState('');
  if(journal)return <Journal path={'/meetings/'+id+'/logs'}/>;
  const runs=query.data||[];const run=runs.find((r:any)=>r.run_id===chosen)||runs.find((r:any)=>r.kind==='pipeline')||runs[0];
  const link=(name:string)=>'/api/meetings/'+id+'/runs/'+run.run_id+'/'+name;
  return <div className="run-results"><p className="notice">Отчёт сохраняется после каждой попытки, включая ошибку и отмену. Результаты доступны здесь и во вкладке «История и файлы»; этапы — в журнале обработки.</p>{query.error&&<p className="error">{query.error.message}</p>}
    {runs.length?<><label>Запуск<select value={run.run_id} onChange={e=>setChosen(e.target.value)}>{runs.map((r:any)=><option key={r.run_id} value={r.run_id}>{date(r.started_at)} · {labels[r.kind]||r.kind} · попытка {r.attempt} · {labels[r.status]||r.status}</option>)}</select></label><p className="mono">{run.run_id}</p><Badge value={run.status}/>{run.error&&<p className="error">{run.error}</p>}
      <div className="table-card"><table><tbody>{[['Ожидание с момента постановки задания',seconds(run.queue_seconds)],['Время обработки',seconds(run.processing_seconds)],['Длительность записи',seconds(run.audio_seconds)],['Время обработки / длительность аудио',run.real_time_factor?.toFixed(3)??'—'],['Речь без двойного подсчёта пересечений',seconds(run.speech_seconds)],['Доля речи',run.speech_fraction==null?'—':(run.speech_fraction*100).toFixed(1)+'%'],['Сегментов',run.segments??'—'],['Слов',run.words??'—'],['Спикеров: всего / известных / неизвестных',run.speaker_counts?`${run.speaker_counts.detected} / ${run.speaker_counts.known} / ${run.speaker_counts.unknown}`:'—'],['Порог сходства голоса',run.speaker_threshold??'—']].map(([label,value])=><tr key={label}><th>{label}</th><td>{value}</td></tr>)}</tbody></table></div>
      <h3>Этапы</h3>{Object.entries(run.stages).map(([name,value]:[string,any])=><div className="row between journal-row" key={name}><span>{labels[name]||name} · {value.status==='ok'?'Завершён':value.status}</span><span>{seconds(value.seconds)} {value.type}</span></div>)}
      {!!run.identities?.length&&<><h3>Идентификация спикеров</h3><p className="muted">Сходство голоса — оценка модели, а не вероятность правильного ответа.</p>{run.identities.map((s:any)=><p key={s.speaker_label}>{s.speaker_label} → {s.speaker_name} · сходство {s.similarity.toFixed(3)}</p>)}</>}
      <h3>Запросы к LLM</h3>{run.llm_calls?.length?run.llm_calls.map((c:any,i:number)=><p key={i}>{c.model} · {seconds(c.seconds)} · {c.status==='ok'?'Завершён':'Ошибка'} · токенов на входе: {c.prompt_eval_count??'нет данных'}, на выходе: {c.eval_count??'нет данных'}</p>):<p className="muted">Нет зарегистрированных запросов.</p>}
      <p className="notice">WER, CER, DER и точность идентификации: нет эталонной разметки. Эти метрики не вычисляются из оценок сходства и времени обработки.</p>
      <h3>Скачать результаты</h3><div className="row wrap">{['report.json','journal.json',...run.artifacts].map((name:string)=><a className="chip" href={link(name)} key={name}>{({"report.json":"Отчёт и метрики","journal.json":"Журнал запуска","protocol.json":"Полный результат","transcript.json":"Стенограмма","summary.json":"Протокол","asr.json":"Результат ASR","diarization.json":"Диаризация","identities.json":"Спикеры"} as Record<string,string>)[name]||name}</a>)}</div><details><summary>Модели и версии</summary><pre>{JSON.stringify(run.models,null,2)}</pre></details><small className="muted">Постоянный том app_data · runs/{id}/{run.run_id}/</small>
    </>:<p>Отчётов пока нет. После завершения первой попытки здесь появятся показатели и ссылки на файлы. Текущее состояние доступно в журнале обработки.</p>}
  </div>
}

export function AdminLogs(){
  const [filters,setFilters]=useState<Record<string,string>>({});const query=new URLSearchParams();
  for(const [key,value] of Object.entries(filters)){if(value)query.set(key,['since','until'].includes(key)?String(new Date(value).getTime()/1000):value)}
  return <><div className="form-grid">{[['level','Уровень'],['meeting_id','Код совещания'],['job_id','Код задания'],['stage','Этап'],['user_id','Код пользователя'],['since','С даты'],['until','По дату']].map(([key,label])=><label key={key}>{label}{key==='level'?<select value={filters[key]||''} onChange={e=>setFilters({...filters,[key]:e.target.value})}><option value="">Все</option>{['INFO','WARNING','ERROR'].map(v=><option key={v}>{v}</option>)}</select>:<input type={['since','until'].includes(key)?'datetime-local':'text'} value={filters[key]||''} onChange={e=>setFilters({...filters,[key]:e.target.value})}/>}</label>)}</div><Journal key={query.toString()} path={'/admin/logs?'+query.toString()}/></>
}
