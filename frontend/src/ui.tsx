import React, {useState, type FormEvent, type ReactNode} from 'react';
import * as Dialog from '@radix-ui/react-dialog';
import {AudioLines, Eye, EyeOff, Upload, X} from 'lucide-react';
const errorText = (error:unknown) => error instanceof Error ? error.message : String(error);
import {labels} from './api';
export function Badge({value}:{value:string}) { return <span className={'badge '+value}><i/>{labels[value] || value}</span> }
export function Empty({title,children}:{title:string,children?:ReactNode}) { return <div className="empty"><AudioLines size={32}/><h3>{title}</h3><p>{children}</p></div> }
export function Button({children,onClick,secondary=false,disabled=false,type='button'}:{children:ReactNode,onClick?:()=>void,secondary?:boolean,disabled?:boolean,type?:'button'|'submit'}) {return <button type={type} className={secondary?'button secondary':'button'} onClick={onClick} disabled={disabled}>{children}</button>}
export function Modal({title,open,onClose,children}:{title:string,open:boolean,onClose:()=>void,children:ReactNode}) {return <Dialog.Root open={open} onOpenChange={v=>!v&&onClose()}><Dialog.Portal><Dialog.Overlay className="overlay"/><Dialog.Content className="modal" aria-describedby={undefined}><div className="row between"><Dialog.Title>{title}</Dialog.Title><Dialog.Close className="icon-button" aria-label="Закрыть"><X size={20}/></Dialog.Close></div>{children}</Dialog.Content></Dialog.Portal></Dialog.Root>}
export function Form({submit,children,button='Сохранить'}:{submit:(data:FormData)=>Promise<unknown>,children:ReactNode,button?:string}) {const [error,setError]=useState('');const [busy,setBusy]=useState(false);async function send(e:FormEvent<HTMLFormElement>){e.preventDefault();const data=new FormData(e.currentTarget);setBusy(true);setError('');try{await submit(data)}catch(e){setError(errorText(e))}finally{setBusy(false)}}return <form onSubmit={send} className="form">{children}{error&&<p role="alert" className="error">{error}</p>}<Button type="submit" disabled={busy}>{busy?'Подождите…':button}</Button></form>}
export function Field({label,name,type='text',value='',required=false}:{label:string,name:string,type?:string,value?:string,required?:boolean}){
  const [visible,setVisible]=useState(false);
  return <label>{label}<span className={type==='password'?'password-field':'field-input'}><input name={name} type={type==='password'&&visible?'text':type} defaultValue={value} required={required} maxLength={type==='password'?128:1000}/>{type==='password'&&<button type="button" className="password-toggle" aria-label={visible?'Скрыть пароль':'Показать пароль'} aria-pressed={visible} onClick={()=>setVisible(!visible)}>{visible?<EyeOff size={19}/>:<Eye size={19}/>}</button>}</span></label>
}

export function FileDrop({file,onChange,accept,label,disabled=false}:{file:File|null,onChange:(file:File|null)=>void,accept:string,label:string,disabled?:boolean}){
  const [dragging,setDragging]=useState(false);const [error,setError]=useState('');
  const select=(files:File[])=>{
    setError('');
    if(files.length!==1){setError('Выберите один файл');return}
    if(!accept.split(',').some(ext=>files[0].name.toLowerCase().endsWith(ext.trim()))){setError('Поддерживаются файлы '+accept);return}
    onChange(files[0]);
  };
  return <div className="file-drop-wrap"><label className={'file-drop'+(dragging?' dragging':'')+(disabled?' disabled':'')} onDragOver={e=>{e.preventDefault();if(!disabled)setDragging(true)}} onDragLeave={e=>{if(!e.currentTarget.contains(e.relatedTarget as Node))setDragging(false)}} onDrop={e=>{e.preventDefault();setDragging(false);if(!disabled)select(Array.from(e.dataTransfer.files))}}><Upload size={22}/><strong>{file?file.name:label}</strong><span>{file?'Файл выбран — можно продолжать':'Перетащите файл сюда или нажмите для выбора'}</span><small>{accept.replaceAll('.','').toUpperCase().replaceAll(',', ' · ')}</small><input type="file" accept={accept} aria-label={label} disabled={disabled} onChange={e=>{if(e.target.files?.length)select(Array.from(e.target.files));e.target.value=''}}/></label>{file&&<button type="button" disabled={disabled} onClick={()=>onChange(null)}>Убрать файл</button>}{error&&<p className="error" role="alert">{error}</p>}</div>
}
