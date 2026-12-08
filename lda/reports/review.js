// Localize only report-owned labels. Draft keys, data attributes and file names stay literal.
const reportLanguage = (() => {
  const picker = document.getElementById('report-language');
  const preference = 'lda.report.language';
  const attributes = ['', 'title', 'aria-label', 'placeholder', 'alt'];
  function apply(el, attribute) {
    const suffix = attribute ? '-' + attribute : '';
    const en = 'data-en' + suffix, zh = 'data-zh' + suffix;
    if (!el.hasAttribute(zh)) el.setAttribute(zh, attribute ? el.getAttribute(attribute) : el.textContent);
    const value = el.getAttribute(picker.value === 'en' ? en : zh);
    if (attribute) el.setAttribute(attribute, value);
    else el.textContent = value;
  }
  function change() {
    document.documentElement.lang = picker.value;
    for (const attr of attributes) {
      const selector = attr ? '[data-en-' + attr + ']' : '[data-en]';
      document.querySelectorAll(selector).forEach(el => apply(el, attr));
    }
  }
  try { if (localStorage.getItem(preference) === 'en') picker.value = 'en'; } catch {}
  const kpiLabels = ['Pipettes','Cells','TDMS files','IV / EP / DT','Recorded duration','Photos','Processing saves','Items to verify'];
  document.querySelectorAll('.kpi > span').forEach((el,i) => { el.dataset.en = kpiLabels[i]; });
  change();
  picker.addEventListener('change', () => {
    change();
    try { localStorage.setItem(preference, picker.value); } catch {}
  });
  return (el, message, attribute = '') => {
    const suffix = attribute ? '-' + attribute : '';
    el.setAttribute('data-zh' + suffix, message.zh);
    el.setAttribute('data-en' + suffix, message.en);
    apply(el, attribute);
  };
})();
for (const thumb of document.querySelectorAll('.photo-thumb')) {
  const image = document.getElementById(thumb.hash.slice(1))?.querySelector('img');
  if (image) thumb.append(image.cloneNode());
}
const inNotebook = Boolean(document.getElementById('lnb-shim'));
const phrase = (zh, en) => ({zh, en});

(() => {
  const key = 'lda.report.v1.' + document.documentElement.dataset.draftKey + '.' + location.pathname;
  const status = document.getElementById('draft-status');
  const fields = [...document.querySelectorAll('[data-draft]')];
  let draft = {};
  let storageAvailable = true;
  function warn(text) {
    reportLanguage(status, text);
    status.classList.add('issue');
    storageAvailable = false;
  }
  if (!inNotebook) {
    try {
      const oldPath = new URL('experiment.html', location.href).pathname;
      const oldKey = 'lda.report.v1.' + document.documentElement.dataset.draftKey + '.' + oldPath;
      const keys = [key, oldKey, document.documentElement.dataset.legacyDraft].filter(Boolean);
      const existing = keys.find(k => localStorage.getItem(k) !== null);
      const saved = existing ? localStorage.getItem(existing) : null;
      if (saved !== null) {
        const parsed = JSON.parse(saved);
        if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw Error();
        draft = parsed;
        if (existing !== key) localStorage.setItem(key, saved);
        reportLanguage(status, phrase('已载入此浏览器的草稿', 'Draft loaded from this browser'));
      } else {
        const probe = key + '.probe';
        localStorage.setItem(probe, '1');
        localStorage.removeItem(probe);
        reportLanguage(status, phrase('草稿自动保存在此浏览器', 'Drafts autosave in this browser'));
      }
    } catch {
      warn(phrase('草稿存储不可用 · 本页修改仅临时保留', 'Browser storage unavailable · Edits last only for this session'));
    }
  }
  function reflect(field) {
    if (field.tagName === 'SELECT') field.dataset.mark = field.value;
    const box = field.closest('.file-notes');
    if (box) {
      const value = field.value.trim().replace(/\s+/g, ' ');
      const recordedNote = box.querySelector('[data-recorded-note]');
      const raw=box.closest('.row.file'), save=box.closest('.trace-save');
      if (raw) raw.classList.toggle('has-note',Boolean(value || recordedNote));
      if (save) save.classList.toggle('has-note',[...save.querySelectorAll('.process-notes textarea')].some(el=>el.value.trim()));
      box.querySelector('.excerpt').textContent = value.slice(0, 38) + (value.length > 38 ? '…' : '');
    }
  }
  function bindDraft(field) {
    const name = field.dataset.draft;
    if (typeof draft[name] === 'string' && (field.tagName !== 'SELECT' ||
        [...field.options].some(opt => opt.value === draft[name]))) field.value = draft[name];
    reflect(field);
    field.addEventListener(field.tagName === 'SELECT' ? 'change' : 'input', () => {
      draft[name] = field.value;
      reflect(field);
      if (inNotebook || !storageAvailable) return;
      try {
        const latest=JSON.parse(localStorage.getItem(key) || '{}');
        draft={...latest,[name]:field.value};
        localStorage.setItem(key, JSON.stringify(draft));
        reportLanguage(status, phrase('草稿已保存在此浏览器', 'Draft saved in this browser'));
      } catch {
        warn(phrase('保存失败 · 本页新修改仅临时保留', 'Save failed · New edits last only for this session'));
      }
    });
  }
  fields.forEach(bindDraft);
  window.ldaBindReportDraft=bindDraft;
  function reveal(target) {
    if (!target) return;
    if (target.matches('details.pip')) target.open = true;
    const pip = target.closest('details.pip');
    if (pip) pip.open = true;
    if (target.closest('.row.hidden')) document.querySelector('#tl [data-f="全部"]').click();
  }
  document.addEventListener('click', event => {
    const link = event.target.closest('a[href^="#"]');
    if (!link || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const target = document.getElementById(link.getAttribute('href').slice(1));
    reveal(target);
    const row = target?.closest('.row');
    if (row) {
      row.animate([{backgroundColor:'#fff1c0'}, {backgroundColor:'transparent'}], {duration:900});
    }
    if (target?.id === 'npa-help') target.open = true;
    if (target?.id === 'experiment-conclusion') target.focus({preventScroll:true});
  });
  const here = document.getElementById(location.hash.slice(1));
  if (here) {
    reveal(here);
    here.scrollIntoView();
  }
})();
(() => {
  const byId = id => document.getElementById(id);
  const node = (tag, text, cls) => {
    const el = document.createElement(tag);
    if (text && typeof text === 'object') reportLanguage(el, text);
    else if (text) el.textContent = text;
    if (cls) el.className = cls;
    return el;
  };
  const nameOf = path => path?.replaceAll('\\','/').split('/').pop() || '';
  const list = byId('npa-results'), status = byId('npa-status'), logBox = byId('event-console');
  const logList = byId('processing-log'), sourceRows = new Map();
  const media = matchMedia('(max-width:1280px)');
  const experimentList = byId('experiment-panel').querySelector('.log');
  const recordingEvents = new Map([...experimentList.querySelectorAll('[data-follow-target]')]
    .map(item => [item.dataset.followTarget, item]));
  const latestProcessing = new Map();
  const visibleRows = new Set();
  let currentRow = null;

  function followItem(log, item) {
    const previous = log.querySelector('[aria-current="true"]');
    if (previous !== item) {
      previous?.removeAttribute('aria-current');
      item?.setAttribute('aria-current', 'true');
    }
    if (!item || !log.clientHeight) return;
    const bounds = log.getBoundingClientRect(), at = item.getBoundingClientRect();
    if (at.top < bounds.top || at.bottom > bounds.bottom) {
      log.scrollTop += at.top - bounds.top - log.clientHeight / 3;
    }
  }
  function followCurrent() {
    if (!currentRow) return;
    const recordId = currentRow.dataset.recordingId || currentRow.id;
    const eventId = currentRow.matches('.trace-save') ? 'event-'+currentRow.id.slice(5) : latestProcessing.get(recordId);
    followItem(experimentList, recordingEvents.get(recordId));
    followItem(logList, eventId && byId(eventId));
    byId('no-source-events').hidden = Boolean(eventId) || !currentRow.matches('.row.file');
  }
  // Record links land 66–80 px below the viewport top. Ignore the sliver
  // of the preceding row above that point when choosing the active event.
  const observer = new IntersectionObserver(entries => {
    for (const entry of entries) {
      if (entry.isIntersecting && entry.target.isConnected) visibleRows.add(entry.target);
      else visibleRows.delete(entry.target);
    }
    const first = [...visibleRows].filter(row => row.isConnected && row.getClientRects().length
      && !row.closest('details.pip:not([open]),details.lnb-proc-pip:not([open])'))
      .sort((a,b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top)[0];
    if (!first || first === currentRow) return;
    const wasProcessing = currentRow?.matches('.trace-save');
    currentRow = first;
    const processing = first.matches('.trace-save');
    if (processing !== Boolean(wasProcessing) && !media.matches && byId('processing-panel').contains(logList)) {
      setLog(processing ? 'processing' : 'experiment');
    } else followCurrent();
  }, {rootMargin:'-84px 0px 0px 0px'});
  document.querySelectorAll('#tl .rows .row').forEach(row => observer.observe(row));
  function positionLog() {
    (media.matches ? byId('inline-events') : byId('rail-events')).append(logBox);
    followCurrent();
  }
  positionLog();
  media.addEventListener('change',positionLog);
  const toggle = byId('show-processing-log');
  // Notebook 1.6.1 installs its own inline host and toggle listeners.
  const inline = inNotebook ? null : node('div', '', 'inline-processing');
  if (inline) {
    inline.id = 'inline-processing';
    inline.hidden = true;
    inline.setAttribute('role', 'region');
    inline.setAttribute('aria-labelledby', toggle.id);
    byId('proc').querySelector('.proc-heading').after(inline);
    toggle.setAttribute('aria-controls', inline.id);
    toggle.setAttribute('aria-expanded', 'false');
    toggle.onclick = () => {
      if (inline.hidden) setLog('experiment');
      placeInline(inline.hidden);
    };
  }
  function placeInline(open) {
    if (!inline || open === !inline.hidden) return;
    const scroll = logList.scrollTop;
    inline.hidden = !open;
    (open ? inline : byId('processing-panel')).append(logList);
    logList.scrollTop = scroll;
    toggle.setAttribute('aria-expanded', String(open));
  }
  function setLog(mode) {
    if (mode === 'processing') placeInline(false);
    for (const key of ['experiment','processing']) {
      byId(key+'-panel').hidden = key !== mode;
      byId(key+'-tab').setAttribute('aria-pressed', String(key === mode));
    }
    followCurrent();
  }
  for (const type of ['experiment','processing']) {
    byId(type+'-tab').onclick = () => setLog(type);
  }
  function jumpToLog(id) {
    setLog('processing');
    const target = id && byId('event-'+id);
    for (const item of logList.querySelectorAll('[aria-current]')) item.removeAttribute('aria-current');
    if (target) {
      const button=target.querySelector('button[aria-expanded=false]');
      if(button) button.click();
      target.setAttribute('aria-current','true'); target.focus({preventScroll:true}); target.scrollIntoView({block:'nearest'}); }
    else logBox.scrollIntoView({block:'nearest'});
  }
  for (const row of document.querySelectorAll('details.pip .row.file')) {
    sourceRows.set(row.dataset.origin,row);
  }
  const seed = JSON.parse(byId('trace-seed').textContent);
  // The timestamp includes the offset of the machine which registered the event.
  const dateTime = e => [e.time.slice(0,10),e.time.slice(11,19)];
  const timeNode = (e, dayOnly=false) => {
    const [day,clock] = dateTime(e), el = node('time',dayOnly ? clock : '', 'trace-time');
    if (!dayOnly) el.append(node('span',day),node('strong',clock));
    el.dateTime = e.time; el.title = day+' '+clock+' '+String(e.time).slice(19); return el;
  };
  function revealLink(path, event, role, index=0) {
    const a = node('a', nameOf(path), 'finder-file');
    const uri = new URL('lda-report-v1://reveal');
    uri.searchParams.set('report',location.href.split('#')[0]); uri.searchParams.set('event',event.id);
    uri.searchParams.set('role',role); uri.searchParams.set('index',index);
    a.href = uri.href;
    const hint = phrase('在文件夹中选中 '+nameOf(path), 'Show '+nameOf(path)+' in its folder');
    reportLanguage(a, hint, 'title');
    reportLanguage(a, hint, 'aria-label');
    return a;
  }
  const anchor = (text,id,cls) => { const a = node('a',text,cls); a.href = '#'+id; return a; };
  const logButton = (text,id) => {
    const btn = node('button',text,'trace-link'); btn.type='button'; btn.onclick=()=>jumpToLog(id); return btn;
  };
  function jumpToEventLink(text,id) {
    const a=anchor(text,'event-'+id,'trace-link');
    a.addEventListener('click',event => {event.preventDefault();jumpToLog(id);}); return a;
  }
  const indexed = new Map();
  let previous = '', pending = false;
  function absorb(entries) {
    for (const e of entries || []) {
      if (!e?.id || typeof e.time!=='string' || !Number.isFinite(Date.parse(e.time)) || !Array.isArray(e.outputs)) continue;
      const prior=indexed.get(e.id), merged={...prior,...e};
      if (prior?.output_info && Array.isArray(e.output_info)) {
        merged.output_info=e.outputs.map((path,i)=>{
          const stored=prior.outputs[i]===path ? prior.output_info[i] : undefined;
          const incoming=e.output_info[i];
          const info={...stored,...incoming};
          if (stored?.wave_style==='outline' && incoming?.wave_style!=='outline') {
            info.wave_png=stored.wave_png;
            info.wave_style=stored.wave_style;
            info.wave_channels=stored.wave_channels;
          }
          return info;
        });
      }
      indexed.set(e.id,merged);
    }
  }
  function rowFor(origin) {
    return sourceRows.get(origin);
  }
  const actions = new Map(Object.entries({
    '保存 H5':'Save H5', '历史 H5':'Historical H5', '保存处理数据':'Save processed data', '载入数据':'Load data',
    '直方图导出':'Export histogram', 'PSD 导出':'Export PSD', '事件检测':'Detect events',
    '电平分析':'Analyze levels', '手动峰值导出':'Export manually selected peaks', 'I–V 拟合':'Fit I–V curve',
    '状态标注':'Label states', '裁切':'Trim', '截取':'Trim', '低通滤波':'Low-pass filter',
    '高通滤波':'High-pass filter', '组合滤波':'Combined filter', '工频谐波拟合':'Fit mains harmonics',
    '基线校正':'Baseline correction', '陷波滤波':'Notch filter', '交流电去噪':'Remove AC noise'
  }));
  function actionText(e, detail = '') {
    const zh = e.action === '保存处理数据' && e.outputs.every(p=>/\.h5$/i.test(p)) ? '保存 H5' : e.action || '';
    const suffix = detail ? ' · '+detail : '';
    return phrase(zh+suffix, (actions.get(zh) || zh)+suffix);
  }
  function buildIndex() {
    const items=[...indexed.values()].sort((a,b)=>Date.parse(a.time)-Date.parse(b.time)
      || a.time.localeCompare(b.time));
    const byOutput=new Map(), byEvent=new Map();
    for (const entry of items) {
      const preceding = byEvent.get(entry.previous_event);
      const parent = entry.input_save_id ? byEvent.get(entry.input_save_id) : (preceding ? preceding.inputParent : byOutput.get(entry.source));
      const e={...entry, kind:entry.kind || 'save', inputParent:parent, preceding};
      e.raw = preceding?.raw || parent?.raw || entry.origin || '';
      e.rawRef = preceding?.rawRef || parent?.rawRef || e;
      byEvent.set(e.id,e);
      for (const path of e.outputs) byOutput.set(path,e);
    }
    return [...byEvent.values()];
  }
  const outputNotes = new Map();
  const number = new Intl.NumberFormat('en-US',{maximumFractionDigits:2});
  function fileFacts(info, path, english) {
    if (info.directory) return english ? 'Folder' : '文件夹';
    const values=[];
    if (Number.isFinite(info.span_s)) {
      const t=info.span_s;
      values.push(t>0 && t<1 ? number.format(t*1000)+' ms' : number.format(t)+' s');
    }
    if (Number.isFinite(info.bytes)) {
      const units=['B','kB','MB','GB','TB'];
      let size=info.bytes, i=0;
      while(size>=1000 && i<units.length-1) {size/=1000; i++;}
      values.push(String(Number(size.toPrecision(3)))+' '+units[i]);
    }
    if (Number.isFinite(info.samples)) values.push(number.format(info.samples)+(english ? ' samples' : ' 点'));
    if (info.rate_hz>0) values.push(info.rate_hz>=1000 ? number.format(info.rate_hz/1000)+' kHz' : number.format(info.rate_hz)+' Hz');
    if (info.channels?.length) {
      const names=info.channels.map(nameOf);
      values.push((new Set(names).size===names.length ? names : info.channels).join(', '));
    }
    return values.join(' · ') || (path.match(/\.([a-z\d]+)$/i)?.[1].toUpperCase() || (english ? 'File' : '文件'));
  }
  function outputNote(event, index, path) {
    const key='result.'+event.id+'.'+index+'.note';
    if (outputNotes.has(key)) return outputNotes.get(key);
    const box=node('details','','file-notes process-notes');
    const sum=node('summary'); sum.append(node('span',phrase('分析备注','Analysis note')),node('span','','excerpt'));
    const field=node('textarea'); field.rows=2; field.dataset.draft=key;
    field.id='result-note-'+event.id+'-'+index;
    reportLanguage(field,phrase(nameOf(path)+' 分析备注',nameOf(path)+' analysis note'),'aria-label');
    reportLanguage(field,phrase('写下对这份结果的判断或下一步想法','Write an interpretation or next step for this result'),'placeholder');
    box.append(sum,field);
    window.ldaBindReportDraft(field);
    outputNotes.set(key,box);
    return box;
  }
  function outputFile(event, index, path) {
    const info=event.output_info?.[index] || {};
    const block=node('div','','output-file');
    if (info.wave_png) {
      const img=node('img','','result-wave');
      img.width=150;img.height=44;
      const labels=(info.wave_channels || []).join(', ');
      reportLanguage(img,phrase(labels+' 波形包络',labels+' waveform envelope'),'alt');
      reportLanguage(img,phrase(labels+' · 各通道独立纵轴',labels+' · Each channel has its own vertical scale'),'title');
      img.src='data:image/png;base64,'+info.wave_png;block.append(img);
    }
    const label=node('div','','output-body');
    label.append(revealLink(path,event,'output',index),node('div',phrase(fileFacts(info,path,false),fileFacts(info,path,true)),'output-facts'),outputNote(event,index,path));
    block.append(label);return block;
  }
  function traceDetails(e) {
    const detail=node('details','','trace-meta save-detail');
    detail.append(node('summary',phrase('处理详情','Processing details')));
    const box=node('div','','trace-detail-body');
    if(e.preceding) {
      const prior = actionText(e.preceding);
      box.append(jumpToEventLink(phrase('上一步 · '+prior.zh,'Previous step · '+prior.en),e.preceding.id));
    }
    if(e.source && (e.source_rel || e.source) !== e.raw) {
      const input=node('div');input.append(node('span',phrase('本次输入 ','Input for this step ')),revealLink(e.source,e,'input'));
      if(e.inputParent) input.append(' · ',anchor(phrase('输入的保存记录','Input save record'),'save-'+e.inputParent.id,'trace-link'));
      box.append(input);
    }
    if(e.parameters && Object.keys(e.parameters).length) {
      const dl=node('dl','','trace-params');
      for(const [key,value] of Object.entries(e.parameters)) dl.append(node('dt',key),node('dd',JSON.stringify(value)));
      box.append(dl);
    }
    if(e.detail) box.append(node('div',e.detail));
    if(e.note) box.append(node('div',e.note));
    box.append(node('small', e.time), node('small',phrase('事件 ID '+e.id,'Event ID '+e.id)));
    detail.append(box);return detail;
  }
  function renderResults(events) {
    const groups=new Map(), saves=events.filter(e=>e.kind==='save');
    for (const e of saves) {
      const key=e.raw || e.source || e.id;
      if (!groups.has(key)) groups.set(key,[]);
      groups.get(key).push(e);
    }
    for (const item of list.querySelectorAll('.trace-save')) {
      observer.unobserve(item);
      visibleRows.delete(item);
    }
    list.replaceChildren();
    document.querySelectorAll('[data-npa-badge]').forEach(link=>{
      link.closest('.row.file').classList.remove('has-analysis'); link.remove();
    });
    // Saves are chronological; Map keeps each source at its first save.
    for (const group of groups.values()) {
      const first=group[0], article=node('article','','source-group'), head=node('div','','source-head');
      const row=first.raw && rowFor(first.raw);
      if (row) head.append(node('span',row.dataset.pip,'source-pip'));
      const name=node('strong','','source-name');
      if (first.raw) name.append(revealLink(first.raw,first.rawRef,'origin'));
      else if (first.source) name.append(revealLink(first.source,first,'input'));
      else reportLanguage(name,phrase('来源文件未登记','Source file not registered'));
      head.append(name,node('span',phrase(group.length+' 次保存',group.length+(group.length===1?' save':' saves')),'source-count'));
      if (row) head.append(anchor(phrase('采集记录','Acquisition record'),row.id,'trace-link'));
      article.append(head);
      for (const e of group) {
        const item=node('div','','trace-save'); item.id='save-'+e.id;
        if (row) item.dataset.recordingId = row.id;
        const body=node('div','','trace-files');
        for (const [i,path] of e.outputs.entries()) body.append(outputFile(e,i,path));
        body.append(traceDetails(e));
        item.classList.toggle('has-note',[...body.querySelectorAll('.process-notes textarea')].some(el=>el.value.trim()));
        const stamp=timeNode(e), action=node('span',actionText(e),'trace-action');
        item.append(stamp,action,body,logButton(phrase('事件','Event'),e.id)); article.append(item);
        observer.observe(item);
      }
      list.append(article);
      if (row) {
        row.classList.add('has-analysis');
        let flags=row.querySelector('.flags');
        if (!flags) { flags=node('div','','flags'); row.querySelector('.main').append(flags); }
        const link=anchor(phrase('处理记录 · '+group.length,'Processing records · '+group.length),'save-'+first.id,'flag good');
        link.dataset.npaBadge=''; flags.append(link);
      }
    }
    const historical = Number(byId('proc').dataset.historyCount);
    byId('npa-count').textContent=saves.length;
    byId('proc-nav-count').textContent=saves.length;
    const outputs = saves.reduce((n,e) => n + e.outputs.length, 0);
    reportLanguage(byId('result-summary'),phrase(
      groups.size+' 个来源 · '+saves.length+' 次保存 · '+outputs+' 个输出 · '+historical+' 条历史判读',
      groups.size+' sources · '+saves.length+' saves · '+outputs+' outputs · '+historical+' historical classifications'));
  }
  function eventResult(e) {
    const p = e.parameters || {};
    if (Number.isFinite(p.start_time) && Number.isFinite(p.end_time)) {
      return number.format(p.start_time)+'–'+number.format(p.end_time)+' s';
    }
    if (Number.isFinite(p.cutoff_hz)) {
      const f = p.cutoff_hz;
      return (f >= 1000 ? number.format(f/1000)+' kHz' : number.format(f)+' Hz');
    }
    const info = e.output_info?.[0];
    if (info && Number.isFinite(info.span_s)) return number.format(info.span_s)+' s';
    return Object.entries(p).filter(([,v]) => ['number','string','boolean'].includes(typeof v))
      .slice(0,2).map(([k,v]) => k+'='+v).join(' · ');
  }
  function renderLog(events) {
    const selected=logList.querySelector('[aria-current]')?.id;
    const expanded=new Set([...logList.querySelectorAll('[aria-expanded="true"]')].map(a=>a.parentElement.id));
    const focused = document.activeElement?.closest('.process-line')?.parentElement.id;
    const scroll=logList.scrollTop;
    logList.replaceChildren();
    latestProcessing.clear();
    const zone = document.documentElement.dataset.experimentZone;
    const options = zone ? {timeZone:zone} : {};
    const dayFormat = new Intl.DateTimeFormat('zh-CN', {...options, year:'numeric', month:'2-digit', day:'2-digit'});
    const minute = new Intl.DateTimeFormat('en-GB', {...options, hour:'2-digit', minute:'2-digit', hourCycle:'h23'});
    let day = '';
    for (const e of [...events].reverse()) {
      const instant = new Date(e.time);
      const offsetDate = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(e.time);
      const date = !zone && offsetDate ? e.time.slice(0,10) : dayFormat.format(instant);
      if (date !== day) { logList.append(node('li', date, 'log-day')); day = date; }
      const li=node('li','','process-event');li.id='event-'+e.id;li.tabIndex=-1;
      const isSave=e.kind==='save';
      const line=isSave ? anchor('','save-'+e.id,'process-line') : node('button','','process-line');
      const row=e.raw && rowFor(e.raw);
      if (row && !latestProcessing.has(row.id) && !(inNotebook && e.kind === 'load')) {
        latestProcessing.set(row.id, li.id);
      }
      const source = nameOf(e.source || e.raw);
      const files = isSave ? e.outputs.map(nameOf).join('、') : source;
      const subject = e.kind === 'process' && e.note ? e.note : files;
      const result = eventResult(e);
      const body = node('span', '', 'lnb-event-body native-event-body');
      if (subject) body.append(node('strong', subject, 'event-subject'));
      body.append(node('span', actionText(e), 'lnb-event-action'));
      const context = [result, row?.dataset.pip, source !== subject ? source : ''].filter(Boolean);
      if (context.length) body.append(node('small', context.join(' · ')));
      const clockNode=node('time',!zone && offsetDate ? e.time.slice(11,16) : minute.format(instant));
      clockNode.dateTime=e.time;
      clockNode.title=e.time;
      line.title=[e.time, files, source !== files ? source : '', e.detail, e.note].filter(Boolean).join(' · ');
      line.append(body, clockNode);
      li.dataset.kind=e.kind; li.append(line);
      if(!isSave) {
        line.type='button';
        const detail=traceDetails(e).lastElementChild;
        if(row) detail.prepend(anchor(phrase('采集记录','Acquisition record'),row.id,'trace-link'));
        detail.id='step-detail-'+e.id;
        detail.hidden=!expanded.has(li.id);
        line.setAttribute('aria-expanded',String(!detail.hidden));
        line.setAttribute('aria-controls',detail.id);
        line.onclick=()=>{detail.hidden=!detail.hidden;line.setAttribute('aria-expanded',String(!detail.hidden));};
        li.append(detail);
      }
      if(li.id===selected) li.setAttribute('aria-current','true');
      logList.append(li);
    }
    if (!events.length && !inNotebook) logList.append(node('li', phrase('暂无处理事件。','No processing events.'), 'log-empty'));
    byId('proc-event-count').textContent=events.length;
    if (focused) byId(focused)?.querySelector('.process-line')?.focus({preventScroll:true});
    logList.scrollTop=scroll;
    if (currentRow && !currentRow.isConnected) currentRow = byId(currentRow.id);
    followCurrent();
  }
  function paint() {
    const revision=JSON.stringify([...indexed.values()]);
    if (revision===previous) return;
    const opened=[...list.querySelectorAll('.save-detail[open]')].map(d=>d.closest('.trace-save').id);
    const focus=document.activeElement;
    const editing=focus?.matches('.process-notes textarea') ? [focus,focus.selectionStart,focus.selectionEnd] : null;
    const events=buildIndex(); renderResults(events); renderLog(events);
    for(const id of opened) {const d=byId(id)?.querySelector('.save-detail');if(d)d.open=true;}
    if(editing && focus.isConnected) {focus.focus({preventScroll:true});focus.setSelectionRange(editing[1],editing[2]);}
    previous=revision;
  }
  window.npaReportResults=(records,activity)=>{
    if (!Array.isArray(records)) return;
    absorb(records); absorb(activity); paint(); status.textContent='';
  };
  absorb(seed); paint();
  if(location.hash.startsWith('#event-')) setLog('processing');
  if(location.hash.startsWith('#event-') || location.hash.startsWith('#save-')) byId(location.hash.slice(1))?.scrollIntoView();
  function sync() {
    if (inNotebook || pending || location.protocol !== 'file:') return;
    pending = true;
    const script = document.createElement('script');
    script.src = byId('processing-records-url').dataset.src+'?t='+Date.now();
    script.onload = script.onerror = () => { pending=false; script.remove(); };
    document.head.append(script);
  }
  const identity = JSON.parse(byId('report-location').textContent);
  if (location.protocol === 'file:') {
    const parts = location.pathname.split('/').map(decodeURIComponent);
    const inPlace = parts.at(-2) === 'Reports' && parts.at(-3) === identity.folder;
    for (const el of document.querySelectorAll('[data-detached-file]')) {
      if (el.id === 'processing-records-url') el.dataset.src = inPlace ? 'Processing/results.js' : el.dataset.detachedFile;
      else if (!inPlace) el.href = el.dataset.detachedFile;

    }
  }
  const launch=byId('npa-launch');
  if(launch && (inNotebook || (location.protocol==='file:' && /Mac/.test(navigator.platform)))){
    launch.hidden=false; byId('npa-help').hidden=false;
    const uri=new URL('lda-report-v1://open');
    uri.searchParams.set('report',location.href.split('#')[0]); launch.href=uri.href;
  }
  byId('npa-sync').addEventListener('click',sync);
  window.addEventListener('focus',sync);
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)sync();});
  if(!inNotebook && location.protocol==='file:'){sync();setInterval(()=>{if(!document.hidden)sync();},10000);}
})();
for (const button of document.querySelectorAll('.filters button')) {
  button.onclick = () => {
    for (const other of document.querySelectorAll('.filters button')) other.classList.toggle('on',other===button);
    const f=button.dataset.f;
    for(const row of document.querySelectorAll('.rows .row')){
      row.classList.toggle('hidden',!(f==='全部'||row.dataset.type===f||(f==='HL' && row.classList.contains('hl'))||(f==='FLAG' && row.dataset.verify==='true')||(f==='有备注' && row.classList.contains('has-note'))||(f==='已处理' && row.classList.contains('has-analysis'))));
      if(f!=='全部'&&!row.classList.contains('hidden')) row.closest('details').open=true;
    }
  };
}

let closedForPrint = [];
window.addEventListener('beforeprint', () => {
  closedForPrint = [...document.querySelectorAll('details.pip:not([open]), details.file-notes:not([open])')];
  closedForPrint.forEach(el => { el.open = true; });
});
window.addEventListener('afterprint', () => {
  closedForPrint.forEach(el => { el.open = false; });
  closedForPrint = [];
});
