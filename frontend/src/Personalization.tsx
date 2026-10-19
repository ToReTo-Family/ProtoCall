import {useEffect, useRef, useState} from 'react';
import {LogOut} from 'lucide-react';
import {api} from './api';
import {Button, Field, Form, Modal} from './ui';

export function Avatar({user,large=false}:{user:any,large?:boolean}){
  return <span className={'avatar'+(large?' avatar-large':'')}>{user.avatar_file_id?<img src={'/api/files/'+user.avatar_file_id} alt={'Аватар '+user.name}/>:user.name[0]?.toUpperCase()}</span>
}

function AvatarEditor({onSaved}:{onSaved:(user:any)=>void}){
  const [url,setUrl]=useState('');const [image,setImage]=useState<HTMLImageElement|null>(null);
  const [zoom,setZoom]=useState(1);const [offset,setOffset]=useState({x:0,y:0});const [error,setError]=useState('');
  const preview=useRef<HTMLCanvasElement>(null);const drag=useRef<{x:number,y:number}|null>(null);
  useEffect(()=>()=>{if(url)URL.revokeObjectURL(url)},[url]);
  useEffect(()=>{if(!url){setImage(null);return}let active=true;const img=new Image();img.onload=()=>{if(!active)return;if(img.naturalWidth*img.naturalHeight>16000000){setError('Не более 16 мегапикселей');setUrl('');return}setImage(img)};img.onerror=()=>{if(active){setError('Не удалось открыть изображение');setUrl('')}};img.src=url;return()=>{active=false}},[url]);
  const draw=(canvas:HTMLCanvasElement)=>{if(!image)return;const ctx=canvas.getContext('2d')!;const scale=Math.max(288/image.naturalWidth,288/image.naturalHeight)*zoom;const width=image.naturalWidth*scale,height=image.naturalHeight*scale;
    const x=Math.max(-(width-288)/2,Math.min((width-288)/2,offset.x));const y=Math.max(-(height-288)/2,Math.min((height-288)/2,offset.y));
    ctx.setTransform(canvas.width/288,0,0,canvas.height/288,0,0);ctx.fillStyle='#fff';ctx.fillRect(0,0,288,288);ctx.drawImage(image,(288-width)/2+x,(288-height)/2+y,width,height)};
  useEffect(()=>{if(preview.current)draw(preview.current)},[image,zoom,offset]);
  return <><label className="upload-button">Загрузить аватар<input type="file" accept="image/jpeg,image/png,image/webp" onChange={e=>{const file=e.target.files?.[0];e.target.value='';if(!file)return;setError('');if(file.size>5*1048576){setError('Не более 5 МБ');return}setImage(null);setZoom(1);setOffset({x:0,y:0});setUrl(URL.createObjectURL(file))}}/></label>{error&&<p className="error" role="alert">{error}</p>}
    <Modal title="Выберите область аватара" open={!!url} onClose={()=>setUrl('')}><Form button="Сохранить аватар" submit={async()=>{if(!image)throw new Error('Дождитесь загрузки изображения');const canvas=document.createElement('canvas');canvas.width=canvas.height=512;draw(canvas);const blob=await new Promise<Blob>((resolve,reject)=>canvas.toBlob(b=>b?resolve(b):reject(new Error('Не удалось обработать фото')),'image/jpeg',.9));const data=new FormData();data.set('file',blob,'avatar.jpg');onSaved(await api('/auth/avatar','POST',data));setUrl('')}}>
      <p className="muted">Переместите фото и настройте масштаб. В приложении будет видна круглая область.</p>
      <div className="crop-area" onPointerDown={e=>{drag.current={x:e.clientX,y:e.clientY};e.currentTarget.setPointerCapture(e.pointerId)}} onPointerUp={()=>{drag.current=null}} onPointerCancel={()=>{drag.current=null}} onPointerMove={e=>{if(!drag.current)return;const dx=(e.clientX-drag.current.x)*288/e.currentTarget.clientWidth,dy=(e.clientY-drag.current.y)*288/e.currentTarget.clientWidth;drag.current={x:e.clientX,y:e.clientY};if(image){const scale=Math.max(288/image.naturalWidth,288/image.naturalHeight)*zoom;const maxX=(image.naturalWidth*scale-288)/2,maxY=(image.naturalHeight*scale-288)/2;setOffset(o=>({x:Math.max(-maxX,Math.min(maxX,o.x+dx)),y:Math.max(-maxY,Math.min(maxY,o.y+dy))}))}}}>
        <canvas width={288} height={288} ref={preview}/><div className="crop-circle"/>
      </div><label>Масштаб<input type="range" min="1" max="3" step="0.01" value={zoom} onChange={e=>setZoom(Number(e.target.value))}/></label>
      <small className="muted">Положение можно задать клавишами стрелок:</small><div className="row">{[['←',-10,0],['↑',0,-10],['↓',0,10],['→',10,0]].map(([label,x,y])=><button type="button" key={label} aria-label={'Сдвинуть фото '+label} onClick={()=>setOffset(o=>({x:o.x+Number(x),y:o.y+Number(y)}))}>{label}</button>)}</div>
    </Form></Modal></>
}

export function Personalization({auth,setAuth,logout}:{auth:any,setAuth:(user:any)=>void,logout:(all?:boolean)=>Promise<void>}){
  const [error,setError]=useState('');
  return <><div className="card profile-card"><Avatar user={auth} large/><h2>{auth.name}</h2><p className="muted">{auth.email}</p><div className="row wrap"><AvatarEditor onSaved={setAuth}/>{auth.avatar_file_id&&<Button secondary onClick={()=>{setError('');api('/auth/avatar','DELETE').then(setAuth).catch(e=>setError(e.message))}}>Удалить аватар</Button>}</div>{error&&<p className="error">{error}</p>}</div>
    <div className="card"><h3>Профиль и оформление</h3><Form submit={async data=>setAuth(await api('/auth/profile','PATCH',{name:String(data.get('name')),theme:String(data.get('theme'))}))}><Field label="Имя" name="name" value={auth.name} required/><label>Тема<select name="theme" defaultValue={auth.theme}><option value="light">Светлая</option><option value="dark">Тёмная</option><option value="system">Как в системе</option></select></label></Form></div>
    <div className="card"><h3>Изменить пароль</h3><Form button="Изменить пароль и выйти" submit={async data=>{if(data.get('password')!==data.get('confirm'))throw new Error('Пароли не совпадают');await api('/auth/password','POST',{old_password:String(data.get('old_password')),password:String(data.get('password'))});setAuth(null)}}><Field label="Текущий пароль" name="old_password" type="password" required/><Field label="Новый пароль" name="password" type="password" required/><Field label="Повторите новый пароль" name="confirm" type="password" required/></Form></div>
    <div className="card"><h3>Сессии</h3><Form button="Выйти из аккаунта" submit={()=>logout()}><p className="muted">Завершить текущую сессию и перейти на главную страницу входа.</p></Form><Button secondary onClick={()=>logout(true).catch(e=>setError(e.message))}><LogOut size={17}/>Выйти на всех устройствах</Button></div></>
}
