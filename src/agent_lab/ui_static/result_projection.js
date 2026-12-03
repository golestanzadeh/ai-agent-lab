// Presentation only. Authorization and audit binding remain in the existing GET.
const node=(tag,value)=>{const n=document.createElement(tag);n.textContent=value;return n;};

export function renderProjection(verified, result, lang, {showSource=false}={}) {
  const fa=lang==='fa-IR';
  const p=result.payload;
  verified.append(node('h3',fa?'نتایج مستند CSV و محاسبات جزئی':'Belegte CSV-Ergebnisse und Teilberechnungen'));
  verified.append(node('p',fa?'ارقام مستند و راستی‌آزمایی‌شده؛ درآمد مشمول مالیات یا استرداد نهایی نیست.':'Belegte, verifizierte Teilbeträge; kein endgültiges zu versteuerndes Einkommen oder Erstattungsbetrag.'));
  if (showSource) verified.append(node('h4',fa?'شواهد CSV':'CSV-Nachweise'));
  verified.append(node('p',`CSV: ${p.csv.status} | ${p.csv.row_count} | +${p.csv.credits} / -${p.csv.debits} EUR | ${p.csv.net} EUR`));
  if (showSource) verified.append(node('h4',fa?'جمع‌های جزئی تأییدشده':'Verifizierte Teilbeträge'));
  const labels={employment_gross_from_this_certificate:fa?'ناخالص گواهی حقوق':'Brutto laut Bescheinigung',employee_expense_allowance_2025:fa?'کسر مقطوع شغلی':'Arbeitnehmer-Pauschbetrag',employment_income_component_using_allowance:fa?'مؤلفهٔ درآمد شغلی؛ نه درآمد مشمول مالیات کل':'Einkünfteanteil aus Arbeit; nicht gesamtes z.v.E.',employee_social_contributions_document_total:fa?'جمع پرداخت‌های بیمه؛ نه کسر قطعی':'Bescheinigte Sozialbeiträge; kein bestätigter Abzug',wage_tax_withheld:fa?'مالیات حقوق کسرشده':'Einbehaltene Lohnsteuer'};
  for(const [k,v] of Object.entries(p.subtotals))if(typeof v==='string')verified.append(node('p',`${labels[k]||k}: ${v} EUR`));
  const conditional=document.createElement('details');conditional.append(node('summary',fa?'ارقام مشروط؛ هنوز پذیرفته نشده':'Bedingte Beträge; noch nicht akzeptiert'));
  const conditionalLabels={school_deduction_if_2025eligibility_and_child_attribution_proved:fa?'شهریه؛ مشروط به شرایط مدرسه و فرزند':'Schulgeld; Schul- und Kindvoraussetzungen offen',section35a_potential_credit_if_year_payment_and_eligibility_proved:fa?'اعتبار خدمات خانه؛ سال و شرایط هنوز باز':'Haushaltsnahe Steuerermäßigung; Jahr und Voraussetzungen offen',total_pension_basic_health_care_if_conditions_hold:fa?'بازنشستگی/درمان/مراقبت؛ برآورد مشروط':'Altersvorsorge/Kranken-/Pflegeversicherung; bedingte Berechnung'};
  for(const [k,v] of Object.entries(p.conditional))conditional.append(node('p',`${conditionalLabels[k]||k}: ${showSource && typeof v==='object' ? JSON.stringify(v) : String(v)}`));verified.append(conditional);
  const links=document.createElement('details');links.append(node('summary',(fa?'پیوندهای سند و بانک: ':'Dokument-Bank-Verknüpfungen: ')+p.links.length));
  for(const l of p.links)links.append(node('p',`${l.document_id} | ${l.page} | ${l.row_id} | ${l.amount} EUR`));verified.append(links);
  const spouseLabels={source_months:fa?'ماه‌های سند':'Belegmonate',zv_brutto_year_to_date:fa?'ZV-Brutto تجمعی فیش دسامبر؛ نه ناخالص مالیاتی تأییدشده':'ZV-Brutto kumuliert laut Dezember; kein bestätigtes Steuerbrutto',bank_credits_2025:fa?'جمع واریزهای واقعی بانک':'Summe tatsächlicher Bankgutschriften',bank_payment_count:fa?'تعداد واریزهای واقعی':'Anzahl tatsächlicher Zahlungen',tax_status:fa?'وضعیت مالیاتی؛ هنوز نهایی نیست':'Steuerstatus; noch nicht abschließend'};
  if(p.spouse_payroll){verified.append(node('h4',fa?'شواهد فیش همسر؛ بدون برون‌یابی، نه پذیرش مالیات نهایی':'Gehaltsbelege der Eheperson; ohne Hochrechnung, keine abschließende Steuerakzeptanz'));for(const [k,v] of Object.entries(p.spouse_payroll))verified.append(node('p',`${spouseLabels[k]||k}: ${showSource && typeof v==='object' ? JSON.stringify(v) : String(v)}`));}
  if (showSource && p.spouse_payroll===null) verified.append(node('p',fa?'شواهد حقوق همسر در این خروجی ثبت نشده است.':'Dieser Projektion sind keine Gehaltsbelege der Eheperson zugeordnet.'));
  verified.append(node('h4',fa?'سؤالات و شواهد باقی‌مانده':'Offene Fragen und Nachweise'));
  for(const q of p.questions)verified.append(node('p',typeof q==='string'?q:q[lang]));
  if (showSource) {
    const source=node('p','');
    const id=node('bdi',result.run_id);
    id.dataset.projectionRun='';
    source.append(node('strong',fa?'اجرای منبع نتیجه: ':'Quelllauf des Ergebnisses: '),id);
    verified.append(source);
  } else {
    verified.append(node('p',result.run_id));
  }
}

const acceptance='VERIFIED_SUBTOTALS_NOT_FINAL_TAX_ACCEPTANCE';
const record=value=>value!==null && typeof value==='object' && !Array.isArray(value);
const shape=(value,keys)=>record(value) && Object.keys(value).length===keys.length &&
  keys.every(key=>Object.hasOwn(value,key));
const text=value=>typeof value==='string';
const token=value=>text(value) && value.trim().length>0;
const digest=value=>text(value) && /^[a-f0-9]{64}$/.test(value);
const amount=value=>token(value) && value.length<=32 &&
  /^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:e[+-]?[0-9]+)?$/i.test(value);
const reference=value=>token(value) || Number.isSafeInteger(value);

function validBody(result,scope) {
  if (!shape(result,['run_id','source_bindings','payload']) || !token(result.run_id) ||
      !Array.isArray(result.source_bindings) || !result.source_bindings.length ||
      !result.source_bindings.every(value=>text(value) && value.startsWith('sha256:') && digest(value.slice(7)))) return false;
  const p=result.payload;
  if (!shape(p,['case_id','tax_year','csv','subtotals','conditional','links','questions','spouse_payroll','acceptance']) ||
      p.case_id!==scope.case_id || p.tax_year!==scope.tax_year || p.acceptance!==acceptance) return false;
  const c=p.csv;
  return shape(c,['source_sha256','row_count','credits','debits','net','status']) &&
    digest(c.source_sha256) && Number.isInteger(c.row_count) && c.row_count>0 && c.row_count<=100000 &&
    token(c.status) && [c.credits,c.debits,c.net].every(amount) &&
    record(p.subtotals) && record(p.conditional) &&
    (p.spouse_payroll===null || record(p.spouse_payroll)) &&
    Array.isArray(p.links) && p.links.length<=10000 &&
    p.links.every(link=>record(link) && token(link.document_id) && reference(link.page) &&
      reference(link.row_id) && amount(link.amount)) &&
    Array.isArray(p.questions) && p.questions.every(q=>text(q) ||
      (shape(q,['fa-IR','de-DE']) && text(q['fa-IR']) && text(q['de-DE'])));
}

const messages={
  loading:['در حال خواندن نتیجهٔ تأییدشدهٔ این پرونده…','Verifiziertes Ergebnis dieses Falls wird geladen…'],
  empty:['برای این پرونده و سال هنوز نتیجهٔ بررسی‌شده ثبت نشده است.','Für diesen Fall und dieses Jahr liegt noch kein geprüftes Ergebnis vor.'],
  unavailable:['نتیجهٔ تأییدشده در دسترس نیست یا خواندن آن مجاز نیست؛ دادهٔ جایگزین نمایش داده نمی‌شود.','Das verifizierte Ergebnis ist nicht verfügbar oder darf nicht gelesen werden; keine Ersatzdaten.'],
  denied:['دسترسی به نتیجهٔ تأییدشده رد شد؛ دادهٔ جایگزین نمایش داده نمی‌شود.','Zugriff auf das verifizierte Ergebnis verweigert; keine Ersatzdaten.'],
  invalid:['محدوده، ساختار یا وضعیت پذیرش نتیجه معتبر نیست؛ هیچ رقمی نمایش داده نمی‌شود.','Umfang, Struktur oder Freigabestatus des Ergebnisses ungültig; es werden keine Beträge angezeigt.'],
  partial:['نتیجهٔ جزئی؛ مالیات یا استرداد نهایی تأیید نشده است.','Teilergebnis; endgültige Steuer oder Erstattung nicht bestätigt.'],
};

async function loadResult(panel) {
  const {caseId,taxYear,lang}=panel.dataset;
  const scope={case_id:caseId,tax_year:Number(taxYear)};
  const status=panel.querySelector('[role="status"]');
  const content=panel.querySelector('[data-projection-content]');
  const state=key=>{
    panel.dataset.state=key;
    status.textContent=messages[key][lang==='fa-IR'?0:1];
  };
  state('loading');
  if (!token(caseId) || !/^[1-9][0-9]{3}$/.test(taxYear) || !['fa-IR','de-DE'].includes(lang)) {
    state('invalid');
    return;
  }
  let response;
  try {
    response=await fetch('/cases/analysis/verified-results?'+new URLSearchParams(scope),{
      method:'GET', credentials:'same-origin', cache:'no-store', mode:'same-origin', redirect:'error',
    });
  } catch {
    state('unavailable');
    return;
  }
  if (!response.ok) {
    // The existing route intentionally collapses some authorization failures into 409.
    state([401,403].includes(response.status)?'denied':'unavailable');
    return;
  }
  try {
    const value=await response.json();
    if (!shape(value,['case_id','tax_year','result']) ||
        value.case_id!==scope.case_id || value.tax_year!==scope.tax_year) {
      state('invalid');
    } else if (value.result===null) {
      state('empty');
    } else if (!validBody(value.result,scope)) {
      state('invalid');
    } else {
      const display=document.createDocumentFragment();
      renderProjection(display,value.result,lang,{showSource:true});
      content.replaceChildren(display);
      state('partial');
    }
  } catch {
    state('invalid');
  }
}

const resultPanel=document.getElementById('case-result-projection');
if (resultPanel) void loadResult(resultPanel);
