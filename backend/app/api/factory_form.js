const code=location.hash.slice(1), form=document.querySelector("form"), btn=document.querySelector("button"), statusLine=document.querySelector("output"), entries=[];
function add(p,tag,text){const el=document.createElement(tag); el.textContent=text||"";p.append(el);return el}
async function call(rows){
 const r=await fetch(location.pathname,{method:"POST",credentials:"omit",headers:{"Content-Type":"application/json"},body:JSON.stringify({code,rows})});
 if(!r.ok)throw Error(r.status===422?"Проверьте данные / 请检查参数":"Форма недоступна. Обратитесь в Берг-Хаус / 表单不可用，请联系供应商");
 return r.json()
}
function update(){
 let count=0;
 for(const {value,basis,confirmation,f} of entries){
  const active=!!(value.value.trim()||basis.value.trim()||confirmation.value);
  value.required=active&&!(f.confirm_hint&&confirmation.value==="Да / 是");
  basis.required=confirmation.required=active;
  if(active&&(!value.required||value.value.trim())&&basis.value.trim()&&confirmation.value)count++;
 }
 statusLine.textContent="Заполнено / 已填写: "+count+" / "+entries.length;btn.disabled=count===0
}
call().then(data=>{
 document.querySelector("h1").textContent=data.model;
 for(const f of data.fields){
  const r=add(document.querySelector("main"),"article"), title=add(r,"div");
  add(title,"b",[f.name,f.zh,f.unit].filter(Boolean).join(" · "));
  if(f.requirement)add(title,"small",[f.requirement,f.requirement_zh].filter(Boolean).join(" / "));
  if(f.hint)add(title,"p","Предварительно / 预填: "+f.hint);
  const value=add(add(r,"label",f.confirm_hint?"Исправление / 更正":"Значение / 实际值"),"input");
  const basis=add(add(r,"label","Основание / 依据"),"input");
  const confirmation=add(add(r,"label","Подтвердить / 确认"),"select");
  for(const opt of ["","Да / 是","Нет / 否"])add(confirmation,"option",opt||"Выбрать / 选择").value=opt;
  value.maxLength=basis.maxLength=2000;entries.push({f,value,basis,confirmation})
 }
 update()
}).catch(e=>statusLine.textContent=e.message);
form.oninput=update;
form.onsubmit=async e=>{
 e.preventDefault();if(btn.disabled)return;
 const rows=Object.fromEntries(entries.filter(x=>x.confirmation.value).map(x=>[x.f.key,{value:x.value.value,basis:x.basis.value,confirmation:x.confirmation.value}]));
 btn.disabled=true;
 try{await call(rows);form.remove();document.getElementById("help").textContent="Ответ передан на проверку / 已提交审核"}
 catch(e){statusLine.textContent=e.message;btn.disabled=false}
}
