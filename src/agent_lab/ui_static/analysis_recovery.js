(() => {
  'use strict';
  const panel=document.getElementById('analysis-readiness');
  if(!panel)return;
  const fa=panel.dataset.lang==='fa-IR';
  const scope={case_id:panel.dataset.caseId,tax_year:panel.dataset.taxYear};
  const area=document.createElement('section');area.id='document-recovery';panel.append(area);
  const node=(tag,value)=>{const n=document.createElement(tag);n.textContent=value;return n;};
  const codes={
    PROVIDER_CONFIGURATION_MISSING:fa?'کلید Gemini در فرایند اجرا تنظیم نشده است؛ پس از اصلاح، یک تلاش جدید را تأیید کنید.':'Der explizite Gemini-Schlüssel fehlt im Prozess. Nach der Konfiguration einen neuen Versuch genehmigen.',
    LEGACY_ERROR_CONTEXT_UNAVAILABLE:fa?'مرحله و traceback خطای قدیمی ذخیره نشده؛ علت قطعی بازیابی نشده است.':'Stufe und Traceback des alten Fehlers wurden nicht gespeichert; Ursache nicht belegt.',
    PROVIDER_OUTCOME_UNCERTAIN:fa?'نتیجهٔ فراخوانی سرویس نامطمئن است؛ تلاش خودکار ممنوع است.':'Der Provider-Ausgang ist ungewiss. Kein automatischer Wiederholungsversuch.',
    AUTHORIZATION_DENIED:fa?'مجوز Kernel رد شد؛ محدوده و Human Gate بررسی شود.':'Kernel-Autorisierung verweigert. Umfang und Human Gate prüfen.',
    DOCUMENT_REJECTED:fa?'هویت یا قالب سند تأیید نشد.':'Dokumentidentität oder Format nicht bestätigt.',
    APPLICATION_ERROR:fa?'خطای برنامه؛ اطلاعات فنی پاک‌سازی‌شده ثبت شده است.':'Anwendungsfehler; bereinigter technischer Kontext gespeichert.'
  };
  function render(p){
    if(p.case_id!==scope.case_id||String(p.tax_year)!==scope.tax_year)return;
    area.replaceChildren();
    for(const d of p.documents.filter(x=>x.diagnostic)){
      const card=document.createElement('article'),diag=d.diagnostic;
      card.append(node('h3',d.filename),node('p',codes[diag.error_code]||codes.APPLICATION_ERROR));
      card.append(node('p',`${diag.error_code} | ${diag.stage} | ${diag.timestamp} | ${diag.run_id}`));
      area.append(card);
    }
    if(p.history.length){const h=document.createElement('details');h.append(node('summary',fa?'تاریخچهٔ تلاش‌های قبلی':'Historie früherer Versuche'));for(const d of p.history)h.append(node('p',`${d.filename} | ${d.processing_status} | ${d.run_id}`));area.append(h);}
  }
  document.addEventListener('case-analysis-progress',e=>render(e.detail));
  fetch('/cases/analysis/progress?'+new URLSearchParams(scope),{cache:'no-store',credentials:'same-origin'}).then(r=>r.ok?r.json():null).then(p=>p&&render(p)).catch(()=>{});
  const verified=document.createElement('section');verified.id='verified-case-results';panel.append(verified);
  fetch('/cases/analysis/verified-results?'+new URLSearchParams(scope),{cache:'no-store',credentials:'same-origin'}).then(r=>{if(!r.ok)throw Error();return r.json();}).then(value=>{
    if(value.case_id!==scope.case_id||String(value.tax_year)!==scope.tax_year)throw Error();
    if(!value.result){verified.append(node('p',fa?'نتیجهٔ تجمیعی تأییدشده هنوز وارد نشده است.':'Noch kein verifiziertes Gesamtergebnis importiert.'));return;}
    return import('./result_projection.js').then(({renderProjection})=>renderProjection(verified,value.result,panel.dataset.lang));
  }).catch(()=>verified.append(node('p',fa?'خواندن نتیجهٔ تجمیعیِ تأییدشده ممکن نیست؛ دادهٔ جایگزین نمایش داده نمی‌شود.':'Verifiziertes Gesamtergebnis nicht verfügbar; keine Ersatzdaten.')));
})();
