const $ = id => document.getElementById(id);
const enc = new TextEncoder();
const rand = n => crypto.getRandomValues(new Uint8Array(n));
const ttl = 24 * 3600000;
let id = location.hash.slice(1), db, key, salt, state, timer, busy = false;
let syncRequested = false;
function status(text, warn = false) {
  $("status").textContent = text;
  $("status").classList.toggle("warn", warn);
}
function network() { $("network").textContent = navigator.onLine ? "Есть сеть" : "Без сети"; }
function storage(operation) {
  return new Promise((ok, fail) => {
    const tx = db.transaction("orders", "readwrite");
    const request = operation(tx.objectStore("orders"));
    tx.oncomplete = () => ok(request.result);
    tx.onabort = () => fail(new Error("Не удалось сохранить данные. Проверьте свободное место."));
  });
}
async function derive(secret) {
  const base = await crypto.subtle.importKey("raw", enc.encode(secret), "PBKDF2", false, ["deriveKey"]);
  return crypto.subtle.deriveKey({name:"PBKDF2",hash:"SHA-256",iterations:600000,salt}, base,
    {name:"AES-GCM",length:256}, false, ["encrypt","decrypt"]);
}
async function save(next) {
  const iv = rand(12);
  const bytes = await crypto.subtle.encrypt({name:"AES-GCM",iv,additionalData:enc.encode(id)}, key, enc.encode(JSON.stringify(next)));
  await storage(s => s.put({salt,iv,bytes}, id));
  state = next;
  render();
}
async function request(path, options = {}) {
  const r = await fetch("/api/" + path, {cache:"no-store", credentials:"same-origin", signal:AbortSignal.timeout(45000), ...options});
  if (!r.ok) {
    const detail = (await r.json().catch(() => ({}))).detail;
    throw Object.assign(new Error(typeof detail === "string" ? detail : "Ошибка CRM " + r.status), {code:r.status});
  }
  return r.json();
}
function resetTimer() {
  clearTimeout(timer);
  timer = setTimeout(() => location.reload(), 15 * 60000);
}
async function verify(previous) {
  const user = await request("auth/me");
  if (previous && user.id !== previous.user) throw new Error("Войдите в CRM под учётной записью исполнителя.");
  let order;
  try {
    order = await request("service/orders/" + id);
  } catch (e) {
    if (e.code !== 403 && e.code !== 404) throw e;
  }
  if (!order || order.engineer_id !== user.id || !order.actions.includes("note")) {
    if (previous) await storage(s => s.delete(id));
    state = key = null;
    $("work").hidden = true;
    $("gate").hidden = true;
    $("title").textContent = "Наряд недоступен";
    $("checks").replaceChildren();
    $("queue").replaceChildren();
    $("notes").reset();
    $("photos").reset();
    throw new Error("Нет доступа к назначенному наряду. Локальная копия удалена.");
  }
  const checks = order.checklist.map(({id,text,done}) => ({id,text,done}));
  const queue = (previous?.queue || []).map(entry => {
    const resolution = order.events.find(e => e.kind === "resolve" && e.result === "applied" && e.payload.event_id === entry.id);
    if (!resolution) return entry;
    const issue = resolution.payload.decision === "accept" ? "Руководитель принял изменение" : "Руководитель отклонил изменение";
    return {...entry, issue, reviewed:true};
  });
  return {user:user.id, number:order.number, version:order.version, checks, editable:order.actions.includes("checklist"),
    verified:Date.now(), device:previous?.device || crypto.randomUUID(), queue};
}
async function run(fn) {
  if (busy) return;
  busy = true;
  const inputs = [...document.querySelectorAll("button,input,textarea")];
  const disabled = inputs.map(el => el.disabled);
  inputs.forEach(el => el.disabled = true);
  try { await fn(); }
  catch (e) {
    status(e.name === "OperationError" ? "Не удалось открыть копию. Проверьте пароль." :
      e.name === "TypeError" || e.name === "TimeoutError" ? "Нет ответа сервера. Проверьте связь и очередь." : e.message, true);
  } finally {
    busy = false;
    inputs.forEach((el,i) => el.disabled = disabled[i]);
    if (state) render();
    // Связь могла восстановиться во время записи в IndexedDB.
    if (syncRequested) {
      syncRequested = false;
      if (state && navigator.onLine) void run(sync);
    }
  }
}
function render() {
  $("gate").hidden = true;
  $("work").hidden = false;
  $("title").textContent = "Наряд " + state.number;
  $("count").textContent = "В очереди · " + state.queue.length;
  $("clear").disabled = !!state.queue.length;
  $("queue").replaceChildren();
  $("checks").replaceChildren();
  for (const entry of state.queue) {
    const li = document.createElement("li");
    li.textContent = entry.label + (entry.issue ? " — " + entry.issue : " · на устройстве");
    if (entry.reviewed) {
      const ack = document.createElement("button");
      ack.className = "light";
      ack.textContent = "Понятно, убрать из очереди";
      ack.disabled = busy;
      ack.onclick = () => run(async () => {
        await save({...state, queue:state.queue.filter(e => e.id !== entry.id)});
        status("Решение осталось в истории наряда.");
      });
      li.append(ack);
    }
    $("queue").append(li);
  }
  for (const item of state.checks) {
    const pending = state.queue.find(e => !e.reviewed && e.payload?.item_id === item.id);
    const label = document.createElement("label"), box = document.createElement("input");
    box.type = "checkbox";
    box.checked = pending?.payload.done ?? item.done;
    box.disabled = busy || !state.editable || !!pending;
    box.onchange = () => run(() => enqueue("checklist", {item_id:item.id, done:box.checked}, item.text));
    label.append(box, item.text);
    $("checks").append(label);
  }
  if (!state.checks.length) $("checks").textContent = "У наряда нет чек-листа.";
}
async function enqueue(kind, payload, label, file) {
  if (Date.now() - state.verified >= ttl) throw new Error("Прошли сутки. Подключитесь к сети и синхронизируйте наряд.");
  const event = {id:crypto.randomUUID(), order_id:id, base_version:state.version, device_id:state.device,
    offline:true, occurred_at:new Date().toISOString(), kind, payload};
  await save({...state, queue:[...state.queue,{...event, label, file}]});
  status("Запись сохранена на устройстве. После смены проверьте очередь.");
}
async function push(entry) {
  const {label,file,issue,reviewed,...event} = entry;
  if (file) {
    const raw = Uint8Array.from(atob(file.data), c => c.charCodeAt(0));
    if (await checksum(raw) !== file.hash) throw new Error("Контрольная сумма фото не совпала. Фото осталось в очереди.");
    const form = new FormData();
    form.set("file", new Blob([raw], {type:file.type}), file.name);
    form.set("event_id", event.id);
    form.set("expected_user_id", state.user);
    form.set("expected_sha256", file.hash);
    form.set("taken_at", event.occurred_at);
    for (const field of ["base_version","offline","device_id"]) form.set(field,event[field]);
    return (await request("service/orders/" + id + "/photos", {method:"POST",body:form})).event;
  }
  return (await request("service/sync/push", {method:"POST",headers:{"Content-Type":"application/json"},
    body:JSON.stringify({expected_user_id:state.user,events:[event]})})).results[0];
}
async function sync() {
  if (!state) return;
  syncRequested = false;
  status("Проверяем назначение и отправляем очередь…");
  await save(await verify(state));
  let sent = 0;
  for (const entry of [...state.queue]) {
    if (entry.reviewed) continue;
    const result = await push(entry);
    if (result?.id !== entry.id) throw new Error("Сервер не подтвердил номер события. Повторите синхронизацию.");
    if (["applied","merged"].includes(result.result)) {
      // Сохраняем отметку и квитанцию одной транзакцией: следующий GET может
      // оборваться. Старый повторный ответ не должен затереть свежий снимок.
      const checks = entry.kind === "checklist" && result.new_version > state.version
        ? state.checks.map(item => item.id === entry.payload.item_id ? {...item, done:entry.payload.done} : item)
        : state.checks;
      await save({...state, checks, queue:state.queue.filter(e => e.id !== entry.id)});
      sent++;
    } else {
      const issue = result.reason || "Нужна проверка руководителя сервиса";
      await save({...state, queue:state.queue.map(e => e.id === entry.id ? {...e,issue,reviewed:result.result === "rejected"} : e)});
    }
  }
  await save(await verify(state));
  status(state.queue.some(e => !e.reviewed) ? "Есть неподтверждённые записи. Покажите очередь руководителю сервиса." :
    state.queue.length ? "Проверьте решения по записям в очереди." :
    "Синхронизация завершена. Отправлено записей — " + sent + ".", !!state.queue.length);
}
async function checksum(bytes) {
  return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",bytes)), x => x.toString(16).padStart(2,"0")).join("");
}
$("notes").onsubmit = e => {
  e.preventDefault();
  run(async () => {
    const hours = $("meter").value;
    const text = [$("text").value.trim(),hours && "Наработка, м·ч — " + hours].filter(Boolean).join(" · ");
    if (!text) throw new Error("Добавьте заметку или показание счётчика.");
    await enqueue("note", hours ? {text, meter_hours:Number(hours)} : {text}, text);
    $("notes").reset();
  });
};
$("photos").onsubmit = e => {
  e.preventDefault();
  run(async () => {
    const image = $("file").files[0];
    if (!image.size || image.size > 10485760 || !/\.(jpe?g|png|webp|heic)$/i.test(image.name)) throw new Error("Нужен снимок JPG, PNG, WEBP или HEIC до 10 МБ.");
    const raw = new Uint8Array(await image.arrayBuffer());
    let binary = "";
    for (let i=0; i<raw.length; i+=8192) binary += String.fromCharCode(...raw.subarray(i,i+8192));
    await enqueue("photo", {}, "Фото · " + image.name, {name:image.name,type:image.type,data:btoa(binary),hash:await checksum(raw)});
    $("photos").reset();
  });
};
$("sync").onclick = () => run(sync);
$("lock").onclick = () => location.reload();
$("clear").onclick = () => run(async () => {
  if (state.queue.length || !confirm("Удалить локальную копию? В CRM история сохранится.")) return;
  await storage(s => s.delete(id));
  state = key = null;
  $("work").hidden = true;
  location.replace("/service");
});
window.addEventListener("online", () => {
  network();
  if (!state) return;
  if (busy) syncRequested = true;
  else void run(sync);
});
window.addEventListener("offline", network);
window.addEventListener("hashchange", () => location.reload());
window.addEventListener("pageshow", e => { if (e.persisted) location.reload(); });
for (const name of ["pointerdown","keydown"]) window.addEventListener(name, resetTimer);
async function start() {
  network();
  if (!navigator.serviceWorker || !navigator.locks || !crypto.subtle) throw new Error("Для автономной работы нужны HTTPS и современный браузер.");
  await navigator.serviceWorker.register("./sw.js");
  await navigator.serviceWorker.ready;
  db = await new Promise((ok, fail) => {
    const req = indexedDB.open("berghaus-field", 1);
    req.onupgradeneeded = () => req.result.createObjectStore("orders");
    req.onsuccess = () => ok(req.result);
    req.onerror = () => fail(req.error);
  });
  if (!id) {
    const ids = await storage(s => s.getAllKeys());
    status(ids.length ? "Откройте сохранённый наряд." : "Откройте назначенный наряд в разделе «Сервис» и подготовьте его при наличии сети.");
    ids.forEach((key,i) => {
      const link = document.createElement("a");
      link.href = "#" + key;
      link.textContent = "Локальная копия " + (i+1);
      $("status").after(link,document.createElement("br"));
    });
    return;
  }
  if (!/^[a-zA-Z0-9-]{8,36}$/.test(id)) throw new Error("Некорректный номер наряда.");
  await navigator.locks.request("bh-field-" + id, {ifAvailable:true}, async lock => {
    if (!lock) throw new Error("Наряд уже открыт в другой вкладке.");
    const stored = await storage(s => s.get(id));
    salt = stored?.salt || rand(16);
    $("gate").hidden = false;
    status(stored ? "Локальная копия защищена паролем." : "Создайте пароль и загрузите наряд до спуска. Через сутки потребуется проверка доступа.");
    $("unlock").textContent = stored ? "Открыть копию" : "Загрузить наряд";
    $("gate").onsubmit = e => {
      e.preventDefault();
      run(async () => {
        key = await derive($("secret").value);
        $("secret").value = "";
        let data;
        if (stored) {
          const raw = await crypto.subtle.decrypt({name:"AES-GCM",iv:stored.iv,additionalData:enc.encode(id)}, key, stored.bytes);
          data = JSON.parse(new TextDecoder().decode(raw));
        }
        if (!data || navigator.onLine || Date.now()-data.verified >= ttl) {
          try { data = await verify(data); }
          catch (err) {
            if (!data || !["TypeError","TimeoutError"].includes(err.name) || Date.now()-data.verified >= ttl) throw err;
          }
        }
        await save(data);
        resetTimer();
        status("Готово к работе без сети. Сохраните ссылку на эту страницу.");
        if (data.queue.length && navigator.onLine) await sync();
      });
    };
    await new Promise(resolve => window.addEventListener("pagehide", resolve, {once:true}));
  });
}
start().catch(e => status(e.message,true));
