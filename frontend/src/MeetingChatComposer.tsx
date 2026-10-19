import {useRef, useState, type FormEvent} from 'react';
import {useQueryClient} from '@tanstack/react-query';
import {Send} from 'lucide-react';
import {api} from './api';
import {FileDrop} from './ui';

export function MeetingChatComposer({id,templates,text,setText,busy,hasDraft}:{id:string,templates:any[],text:string,setText:(text:string)=>void,busy:boolean,hasDraft:boolean}){
  const [templateId,setTemplateId]=useState('');const [file,setFile]=useState<File|null>(null);
  const [sending,setSending]=useState(false);const [error,setError]=useState('');const inFlight=useRef(false);const qc=useQueryClient();
  async function send(event:FormEvent){
    event.preventDefault();if(inFlight.current||busy||(!text.trim()&&!file&&!templateId))return;
    inFlight.current=true;setSending(true);setError('');
    try{
      let selected=templateId;
      if(file){
        const data=new FormData();data.append('name',file.name.slice(0,200));data.append('kind','content');data.append('file',file);
        const template=await api('/templates','POST',data);selected=template.id;setTemplateId(selected);setFile(null);
        await qc.invalidateQueries({queryKey:['/templates']});
      }
      await api('/meetings/'+id+'/chat','POST',{text:text.trim()||'Изучи шаблон, уточни требования и помоги применить его к протоколу.',template_id:selected||null});
      setText('');await qc.invalidateQueries({queryKey:['/meetings/'+id]});
    }catch(e){setError(e instanceof Error?e.message:'Не удалось отправить сообщение')}
    finally{inFlight.current=false;setSending(false)}
  }
  return <form className="chat-compose" onSubmit={send}>
    <select aria-label="Шаблон содержания" value={templateId} disabled={sending} onChange={e=>{setTemplateId(e.target.value);setFile(null)}}><option value="">Продолжить без нового шаблона…</option>{templates.filter(t=>t.kind==='content'&&!t.archived).map(t=><option value={t.id} key={t.id}>{t.name}</option>)}</select>
    <FileDrop file={file} onChange={setFile} accept=".docx,.txt,.md" label="Шаблон для обсуждения" disabled={sending}/>
    <textarea placeholder="Напишите требования к шаблону, задайте вопрос или предложите правку…" aria-label="Сообщение модели" value={text} maxLength={12000} onChange={e=>setText(e.target.value)} disabled={sending}/>
    {!hasDraft&&<p className="muted chat-hint">Можно обсудить шаблон уже сейчас. Факты совещания станут доступны после обработки записи.</p>}
    {error&&<p className="error" role="alert">{error}</p>}
    <div className="row between"><small>{sending?'Отправляем шаблон и сообщение…':busy?'Дождитесь ответа модели':'Добавьте пожелания к шаблону или отправьте его отдельно. Правки применяются после вашего решения.'}</small><button className="send" type="submit" disabled={(!text.trim()&&!file&&!templateId)||busy||sending} aria-label="Отправить"><Send size={18}/></button></div>
  </form>
}
