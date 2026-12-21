import {useEffect, useState} from 'react'
import {ArrowUpRight, ArrowUp, BookOpen, Check, CircleCheck, Copy, Download, Mic, AudioLines, Cpu, ShieldCheck, Timer, Settings2, Menu, X} from 'lucide-react'
import '@fontsource-variable/inter'
import '@fontsource-variable/manrope'

const sections = ['Обзор','Исправления','Установка']
const ids = ['overview','fixes','install']
const changes = [
  [Mic,'Голосовая активация','Ассистент слышит команду сразу после имени. Слово активации можно изменить в настройках.'],
  [Cpu,'Подключение к ИИ','Проверьте модель до сохранения настроек. Если выбран один провайдер, запрос уйдёт только ему.'],
  [AudioLines,'Озвучка ответов','После остановки речи предыдущая реплика больше не прерывает воспроизведение новой.'],
  [ShieldCheck,'Управление питанием','Перед выключением или перезагрузкой ПК ассистент запрашивает подтверждение.'],
  [Timer,'Работа таймера','Отменённый таймер больше не сбрасывает новый. Остаток времени выводится в минутах и секундах.'],
  [Settings2,'Настройки и память','Исправлена загрузка настроек и истории диалога при некорректной структуре данных.'],
] as const
const commands = ['python -m venv .venv', '.\\.venv\\Scripts\\python.exe -m pip install -r requirements.txt','.\\.venv\\Scripts\\python.exe app.py']
function Brand(){return <a className="brand" href="#overview"><svg width="36" height="36" viewBox="0 0 36 36" fill="none" stroke="currentColor" strokeWidth="4" strokeLinecap="round"><path d="M3 15v6m7-12v18M17 3v30m7-22v14m7-10v6"/></svg>Jarvis</a>}
function Github(){return <a className="github" href="https://github.com/mukhametshin-s/Jarvis" target="_blank" rel="noreferrer"><svg width="19" height="19" viewBox="0 0 16 16" fill="currentColor"><path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82a7.65 7.65 0 0 1 4 0c1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48l-.01 2.2c0 .21.15.46.55.38A8.013 8.013 0 0 0 16 8c0-4.42-3.58-8-8-8Z"/></svg>GitHub<ArrowUpRight size={16}/></a>}
function Command({line}:{line:string}){
 const [copied,set] = useState(false)
 async function copy(){
  try{await navigator.clipboard.writeText(line)}catch{
   const el = document.createElement('textarea'); el.value=line;document.body.append(el); el.select(); const done=document.execCommand('copy');el.remove();if(!done)return
  }
  set(true);setTimeout(()=>set(false),1800)
 }
 return <div className="command"><code>{line}</code><button title="Копировать команду" aria-label={copied?'Скопировано':'Копировать команду'} onClick={copy}>{copied?<Check color="var(--cyan)"/>:<Copy/>}</button></div>
}
export default function App(){
 const [active,setActive]=useState(0),[menu,open]=useState(false)
 useEffect(()=>{
  function scroll(){setActive(window.scrollY+innerHeight>=document.documentElement.scrollHeight-5?2:ids.reduce((n,id,i)=>document.getElementById(id)!.getBoundingClientRect().top<160?i:n,0))}
  scroll();window.addEventListener('scroll',scroll);return ()=>window.removeEventListener('scroll',scroll)
 },[])
 return <><header><div className="wrap head"><Brand/><nav className={menu?'show':''}>{sections.map((name,i)=><a key={name} className={active===i?'active':''} href={'#'+ids[i]} onClick={()=>open(false)}>{name}</a>)}</nav><Github/><button className="menu" aria-label="Меню" aria-expanded={menu} onClick={()=>open(!menu)}>{menu?<X/>:<Menu/>}</button></div></header>
 <main><section id="overview"><div className="wrap hero">
 <img src="/voice.jpg" alt=""/>
 <div className="intro"><span className="pill"><i/>Исправленная версия</span>
 <h1>Jarvis<span>.</span></h1>
 <p>Голосовой ассистент для Windows<br/>с поддержкой Gemini, OpenRouter и Ollama.</p>
 <div className="actions"><a className="primary" download href="/Jarvis-fixed.zip"><Download size={20}/>Скачать ZIP</a><a className="secondary" href="#install"><BookOpen size={20}/>Установка</a></div>
 <div className="meta"><svg viewBox="0 0 20 20" width="16" height="16" fill="currentColor"><path d="M0 3l8-1v7H0zm9.3-1.2L20 0v9.1H9.3zM0 10.3h8v7L0 16zm9.3 0H20V20L9.3 18z"/></svg> Windows 10/11 <b/> <svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><path id="py" fillRule="evenodd" d="M12 1C7 1 7 2 7 5v1h5v1H5C0 7 0 17 5 17h1v-3c0-2 1.5-3 3.5-3H15c2 0 3-1 3-3V4c0-2-1-3-6-3M10 3a1 1 0 1 0 0 2 1 1 0 0 0 0-2"/><use href="#py" transform="rotate(180 12 12)"/></svg> Python 3.11+</div>
 </div></div></section>
 <section id="fixes" className="wrap"><div className="sectionTitle"><h2>Что исправлено</h2><span><CircleCheck size={17}/>16 тестов пройдено</span></div>
 <div className="cards">{changes.map(([Icon,title,desc])=><article key={title}><div className="icon"><Icon size={23} strokeWidth={1.8}/></div><h3>{title}</h3><p>{desc}</p></article>)}</div></section>
 <section className="wrap" id="install"><h2>Установка</h2><p>Установите Python 3.11+ x64 и Microsoft Edge WebView2. Распакуйте <a href="/Jarvis-fixed.zip" download>ZIP-архив</a>, откройте PowerShell в папке Jarvis и выполните команды по порядку.</p>
 {commands.map(c=><Command key={c} line={c}/>)}
 <p>После запуска скажите «Пятница, сколько времени?» или введите «время». Для распознавания речи нужен интернет. Время, таймер и другие локальные команды работают без обращения к ИИ.</p></section>
 </main><footer><div className="wrap"><Brand/><a href="#overview">Наверх <ArrowUp size={16}/></a></div></footer></>
}
