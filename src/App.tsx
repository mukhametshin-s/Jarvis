import {useEffect, useRef, useState} from 'react'
import {ArrowUpRight, ArrowUp, BookOpen, Calculator, Check, CircleCheck, Copy, Download, FileText, Mic, AudioLines, Cpu, PackageCheck, ShieldCheck, Timer, Settings2, Menu, X} from 'lucide-react'
import '@fontsource-variable/inter'
import '@fontsource-variable/manrope'

const REPO = 'https://github.com/mukhametshin-s/Jarvis'
const INSTALLER = REPO + '/releases/latest/download/Jarvis-Setup-x64.exe'
const CHECKSUM = INSTALLER + '.sha256'
const SOURCE_ZIP = REPO + '/archive/refs/heads/main.zip'
const sections = ['Обзор','Исправления','Установка']
const ids = ['overview','fixes','install']
const changes = [
  [Mic,'Голосовая активация','Ассистент слышит команду сразу после имени. Слово активации можно изменить в настройках.'],
  [Cpu,'Подключение к ИИ','Проверьте модель до сохранения настроек. Если выбран один провайдер, запрос уйдёт только ему.'],
  [AudioLines,'Озвучка ответов','После остановки речи предыдущая реплика больше не прерывает воспроизведение новой.'],
  [ShieldCheck,'Управление питанием','Перед выключением или перезагрузкой ПК ассистент запрашивает подтверждение.'],
  [Timer,'Работа таймера','Отменённый таймер больше не сбрасывает новый. Остаток времени выводится в минутах и секундах.'],
  [Settings2,'Настройки и память','Исправлена загрузка настроек и истории диалога при некорректной структуре данных.'],
  [PackageCheck,'Установщик для Windows','Один файл: ярлык в «Пуск», автозапуск по желанию, удаление через «Приложения». Python и права администратора не нужны. Нет WebView2 — установщик скачает его сам.'],
  [FileText,'Данные и журнал','Настройки, ключи и память лежат в %APPDATA%\\Jarvis и не теряются при обновлении. Ошибки пишутся в jarvis.log, второй запуск не создаёт дубль.'],
  [Calculator,'Защита калькулятора','Выражения вроде 9^9^9^9 больше не подвешивают ассистента, а ответ «Да.» с точкой принимается как подтверждение.'],
] as const
const commands = ['git clone https://github.com/mukhametshin-s/Jarvis.git','cd Jarvis\\Jarvis','py -3.11 -m venv .venv','.\\.venv\\Scripts\\python.exe -m pip install -r requirements.txt','.\\.venv\\Scripts\\python.exe app.py']
const steps = [
  ['Скачайте установщик','Файл Jarvis-Setup-x64.exe из последнего релиза на GitHub. Рядом лежит контрольная сумма SHA-256.'],
  ['Запустите его','Windows может показать SmartScreen, потому что установщик пока без цифровой подписи. Нажмите «Подробнее» → «Выполнить в любом случае».'],
  ['Выберите параметры','Ярлык на рабочем столе и автозапуск — по желанию. Если нет Microsoft Edge WebView2, установщик скачает и поставит его сам.'],
  ['Подключите ИИ и говорите','Нажмите на сферу и спросите «Сколько времени?» или введите «время». В настройках HUD выберите Gemini, OpenRouter или Ollama.'],
] as const
function Brand(){return <a className="brand" href="#overview"><svg width="36" height="36" viewBox="0 0 36 36" fill="none" stroke="currentColor" strokeWidth="4" strokeLinecap="round"><path d="M3 15v6m7-12v18M17 3v30m7-22v14m7-10v6"/></svg>Jarvis</a>}
function Github(){return <a className="github" href="https://github.com/mukhametshin-s/Jarvis" target="_blank" rel="noreferrer"><svg width="19" height="19" viewBox="0 0 16 16" fill="currentColor"><path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82a7.65 7.65 0 0 1 4 0c1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48l-.01 2.2c0 .21.15.46.55.38A8.013 8.013 0 0 0 16 8c0-4.42-3.58-8-8-8Z"/></svg>GitHub<ArrowUpRight size={16}/></a>}
function Command({line}:{line:string}){
 const [copied,set] = useState(false)
 const timerRef = useRef<ReturnType<typeof setTimeout>|null>(null)
 useEffect(()=>()=>{if(timerRef.current)clearTimeout(timerRef.current)},[])
 async function copy(){
  try{await navigator.clipboard.writeText(line)}catch{
   const el = document.createElement('textarea'); el.value=line;document.body.append(el); el.select(); const done=document.execCommand('copy');el.remove();if(!done)return
  }
  set(true)
  if(timerRef.current)clearTimeout(timerRef.current)
  timerRef.current = setTimeout(()=>set(false),1800)
 }
 return <div className="command"><code>{line}</code><button title="Копировать команду" aria-label={copied?'Скопировано':'Копировать команду'} onClick={copy}>{copied?<Check color="var(--cyan)"/>:<Copy/>}</button></div>
}
export default function App(){
 const [active,setActive]=useState(0),[menu,open]=useState(false)
 useEffect(()=>{
  function scroll(){setActive(window.scrollY+innerHeight>=document.documentElement.scrollHeight-5?2:ids.reduce((n,id,i)=>{const el=document.getElementById(id);return el&&el.getBoundingClientRect().top<160?i:n},0))}
  scroll();window.addEventListener('scroll',scroll);return ()=>window.removeEventListener('scroll',scroll)
 },[])
 return <><header><div className="wrap head"><Brand/><nav className={menu?'show':''}>{sections.map((name,i)=><a key={name} className={active===i?'active':''} href={'#'+ids[i]} onClick={()=>open(false)}>{name}</a>)}</nav><Github/><button className="menu" aria-label="Меню" aria-expanded={menu} onClick={()=>open(!menu)}>{menu?<X/>:<Menu/>}</button></div></header>
 <main><section id="overview"><div className="wrap hero">
 <img src="/voice.jpg" alt=""/>
 <div className="intro"><span className="pill"><i/>Установщик для Windows</span>
 <h1>Jarvis<span>.</span></h1>
 <p>Голосовой ассистент для Windows<br/>с поддержкой Gemini, OpenRouter и Ollama.</p>
 <div className="actions"><a className="primary" href={INSTALLER}><Download size={20}/>Скачать установщик</a><a className="secondary" href="#install"><BookOpen size={20}/>Как установить</a></div>
 <div className="meta"><svg viewBox="0 0 20 20" width="16" height="16" fill="currentColor"><path d="M0 3l8-1v7H0zm9.3-1.2L20 0v9.1H9.3zM0 10.3h8v7L0 16zm9.3 0H20V20L9.3 18z"/></svg> Windows 10/11 x64 <b/> <svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><path id="py" fillRule="evenodd" d="M12 1C7 1 7 2 7 5v1h5v1H5C0 7 0 17 5 17h1v-3c0-2 1.5-3 3.5-3H15c2 0 3-1 3-3V4c0-2-1-3-6-3M10 3a1 1 0 1 0 0 2 1 1 0 0 0 0-2"/><use href="#py" transform="rotate(180 12 12)"/></svg> Python не нужен</div>
 </div></div></section>
 <section id="fixes" className="wrap"><div className="sectionTitle"><h2>Что исправлено</h2><span><CircleCheck size={17}/>158 тестов и сборка проверены в CI</span></div>
 <div className="cards">{changes.map(([Icon,title,desc])=><article key={title}><div className="icon"><Icon size={23} strokeWidth={1.8}/></div><h3>{title}</h3><p>{desc}</p></article>)}</div></section>
 <section className="wrap" id="install"><h2>Установка</h2>
 <ol className="steps">{steps.map(([title,desc],i)=><li key={title}><b>{i+1}</b><div><h3>{title}</h3><p>{desc}</p></div></li>)}</ol>
 <div className="actions"><a className="primary" href={INSTALLER}><Download size={20}/>Скачать установщик</a><a className="secondary" href={CHECKSUM}><ShieldCheck size={20}/>SHA-256</a></div>
 <p>Нужна Windows 10/11 x64, микрофон и интернет: для распознавания речи используется сервис Google. Время, таймер и другие локальные команды работают без ИИ. Выключение и перезагрузка всегда требуют подтверждения.</p>
 <h3 className="dev">Запуск из исходников</h3>
 <p>Для разработчиков: нужны Python 3.11 x64 и Microsoft Edge WebView2. Можно <a href={SOURCE_ZIP}>скачать исходники ZIP</a> или выполнить в PowerShell:</p>
 {commands.map(c=><Command key={c} line={c}/>)}</section>
 </main><footer><div className="wrap"><Brand/><a href="#overview">Наверх <ArrowUp size={16}/></a></div></footer></>
}
