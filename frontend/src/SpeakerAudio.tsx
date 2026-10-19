import {useRef, useState, type DragEvent, type ReactNode} from 'react';
import {useQueryClient} from '@tanstack/react-query';
import {Upload} from 'lucide-react';
import {api} from './api';
import {Button} from './ui';

const accept='.wav,.mp3,.m4a,.flac,.ogg,.mp4,.webm';
type Item={id:number,file:File,status:'pending'|'uploading'|'done'|'failed'|'invalid',error?:string};

export function useFileDrag(enabled:boolean, receive:(files:File[])=>void){
  const [dragging,setDragging]=useState(false);const depth=useRef(0);
  const files=(e:DragEvent)=>Array.from(e.dataTransfer.types).includes('Files');
  return {dragging,handlers:{
    onDragEnter:(e:DragEvent)=>{if(files(e)){e.preventDefault();depth.current++;if(enabled)setDragging(true)}},
    onDragOver:(e:DragEvent)=>{if(files(e)){e.preventDefault();e.dataTransfer.dropEffect=enabled?'copy':'none'}},
    onDragLeave:()=>{depth.current=Math.max(0,depth.current-1);if(!depth.current)setDragging(false)},
    onDrop:(e:DragEvent)=>{if(files(e)){e.preventDefault();e.stopPropagation();depth.current=0;setDragging(false);if(enabled)receive(Array.from(e.dataTransfer.files))}}
  }};
}

export function useSampleQueue(speakerId?:string){
  const [items,setItems]=useState<Item[]>([]);const latest=useRef<Item[]>([]);const serial=useRef(0);const lock=useRef(false);const [busy,setBusy]=useState(false);const qc=useQueryClient();
  const update=(next:Item[])=>{latest.current=next;setItems(next)};
  const patch=(id:number,values:Partial<Item>)=>update(latest.current.map(x=>x.id===id?{...x,...values}:x));
  const upload=async(id=speakerId)=>{
    if(!id||lock.current)return false;
    lock.current=true;setBusy(true);
    try{
      for(const item of latest.current.filter(x=>x.status==='pending'||x.status==='failed')){
        patch(item.id,{status:'uploading',error:undefined});
        try{const data=new FormData();data.append('file',item.file);await api('/speakers/'+id+'/samples','POST',data);patch(item.id,{status:'done'})}
        catch(error){patch(item.id,{status:'failed',error:error instanceof Error?error.message:'Не удалось загрузить файл'})}
      }
      await qc.invalidateQueries();
      return latest.current.every(x=>x.status==='done');
    }finally{lock.current=false;setBusy(false)}
  };
  const add=(files:File[])=>{
    if(lock.current)return;
    const additions:Item[]=files.map(file=>{
      const error=!accept.split(',').some(ext=>file.name.toLowerCase().endsWith(ext))?'Неподдерживаемый формат':file.size>50*1048576?'Размер больше 50 МБ':undefined;
      return {id:++serial.current,file,status:error?'invalid':'pending',error};
    });
    update([...latest.current,...additions]);if(speakerId)void upload(speakerId);
  };
  return {items,busy,add,upload,remove:(id:number)=>{if(!lock.current)update(latest.current.filter(x=>x.id!==id))}};
}

export function SampleQueue({queue}:{queue:ReturnType<typeof useSampleQueue>}){
  return <div className="sample-queue" aria-live="polite">{queue.items.map(item=><div className="sample-queue-row" key={item.id}>
    <span>{item.file.name}<small>{({pending:'Будет загружен после сохранения',uploading:'Загрузка…',done:'Загружен, поставлен на подготовку',failed:'Ошибка загрузки',invalid:'Файл не принят'})[item.status]}{item.error?' · '+item.error:''}</small></span>
    {item.status!=='done'&&<button type="button" disabled={queue.busy} onClick={()=>queue.remove(item.id)}>Убрать</button>}
  </div>)}</div>;
}

export function SamplePicker({queue}:{queue:ReturnType<typeof useSampleQueue>}){
  const input=useRef<HTMLInputElement>(null);
  return <div className="speaker-upload-hint"><Upload size={25}/><strong>Перетащите аудио на карточку или выберите файлы</strong><span>Несколько файлов · до 50 МБ каждый · от 1 до 600 секунд</span>
    <input ref={input} className="visually-hidden" tabIndex={-1} type="file" multiple accept={accept} disabled={queue.busy} aria-label="Голосовые образцы" onChange={e=>{queue.add(Array.from(e.target.files||[]));e.target.value=''}}/>
    <Button secondary disabled={queue.busy} onClick={()=>input.current?.click()}>Выбрать аудио</Button>
  </div>;
}

export function SpeakerDropSurface({queue,enabled=true,children}:{queue:ReturnType<typeof useSampleQueue>,enabled?:boolean,children:ReactNode}){
  const drag=useFileDrag(enabled&&!queue.busy,queue.add);
  return <div className={'speaker-card speaker-drop-surface'+(drag.dragging?' dragging':'')} {...drag.handlers}>{children}</div>;
}
