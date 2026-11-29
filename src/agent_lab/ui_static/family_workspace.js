(() => {
  const root = document.querySelector('.family-workspace');
  if (!root) return;
  const fa = root.dataset.lang === 'fa-IR';
  const status = root.querySelector('#family-status');
  if (!root.dataset.runId) {
    status.textContent = root.dataset.lang === 'fa-IR'
      ? 'برای این پرونده هنوز زمینهٔ اجرای مجاز ثبت نشده یا انتخاب آن مبهم است. ثبت شخص مسدود است؛ هیچ Run جدیدی ساخته نشده است.'
      : 'Für diesen Fall fehlt ein eindeutiger gespeicherter Laufkontext. Speichern bleibt gesperrt; es wurde kein neuer Lauf angelegt.';
    return;
  }
  const people = root.querySelector('#family-people');
  const form = root.querySelector('#family-editor');
  const add = root.querySelector('#family-add');
  const recover = root.querySelector('#family-recover');
  let recovery = null;
  let pendingWork = [];
  const pendingBox = root.querySelector("#family-mutation-pending");
  const relationships = root.querySelector('#family-relationships');
  const relationshipForm = root.querySelector('#family-relationship-form');
  const primaryForm = root.querySelector('#family-primary-form');
  const endpoint = '/family/persons?' + new URLSearchParams({case_id: root.dataset.caseId,
    tax_year: root.dataset.taxYear, run_id: root.dataset.runId});
  let action = 'create';
  let busy = false;
  const labels = {
    PRIMARY_TAXPAYER: fa ? 'مؤدی اصلی' : 'Steuerpflichtige Person',
    SPOUSE_OR_PARTNER: fa ? 'همسر' : 'Ehepartner/in',
    CHILD: fa ? 'فرزند' : 'Kind',
    OTHER_DEPENDENT_OR_RELEVANT_PERSON: fa ? 'شخص مرتبط دیگر' : 'Weitere Person'
  };
  function text(tag, value) {
    const element = document.createElement(tag);
    element.textContent = value;
    return element;
  }
  function unavailable() {
    add.disabled = true;
    form.hidden = true;
    relationshipForm.hidden = true;
    if (primaryForm) primaryForm.hidden = true;
    people.replaceChildren();
    relationships.replaceChildren();
    status.textContent = fa
      ? 'خواندن یا ذخیره ممکن نشد. اتصال مجاز Identity، پرونده/سال/Run و شواهد مالک باید معتبر باشند. هیچ ثبت موفقی تأیید نشده است.'
      : 'Lesen oder Speichern fehlgeschlagen. Identity, Fall/Jahr/Run und Eigentümerbelege müssen autorisiert sein. Keine erfolgreiche Speicherung bestätigt.';
  }
  function open(person) {
    action = person ? 'correct' : 'create';
    form.reset();
    root.querySelector("#family-form-title").textContent=person ? (fa ? "اصلاح مشخصات شخص" : "Person korrigieren") : (fa ? "افزودن شخص" : "Person hinzufügen");
    form.hidden = false;
    form.elements.namedItem('role').disabled = !!person;
    if (person) {
      const values = {...person.attributes, person_id: person.person_id, role: person.role};
      for (const [key, value] of Object.entries(values)) {
        const field = form.elements.namedItem(key);
        if (field) field.value = value;
      }
    }
    form.querySelector('input[name="first_name"]').focus();
  }
  async function loadPending() {
    const response = await fetch(endpoint.replace('/family/persons?', '/family/pending?'), {cache:'no-store', credentials:'same-origin'});
    if (!response.ok) return;
    const data = await response.json();
    if (!Array.isArray(data.pending)) throw new Error('Invalid pending work');
    pendingWork = data.pending;
    pendingBox.replaceChildren();
    for (const work of pendingWork) {
      const button = text('button', fa ? 'تکمیل عملیات قبلی با همان مجوز و شناسه' : 'Vorherigen Vorgang mit gleicher Autorisierung abschließen');
      button.type = 'button';
      button.addEventListener('click', async () => {
        if (busy) return;
        busy = true; button.disabled = true;
        try {
          const reply = await fetch(endpoint.replace('/family/persons?', '/family/persons/recover?'), {
            method:'POST', credentials:'same-origin', headers:{'Content-Type':'application/json'},
            body:JSON.stringify({workflow_id:work.workflow_id})});
          if (!reply.ok) throw new Error('Original recovery remains blocked');
          await loadPending(); await load();
        } catch (_) {
          status.textContent = fa ? 'بازیابی عملیات اصلی هنوز نیازمند مجوز معتبر یا تطبیق شواهد است. ثبت جدید را تکرار نکنید.'
            : 'Originalvorgang benötigt gültige Autorisierung oder Belegabgleich. Keine neue Registrierung starten.';
        } finally {busy = false; button.disabled = false;}
      });
      pendingBox.append(button);
    }
    if (pendingWork.length) add.disabled = true;
  }
  async function load(resume = false) {
    recover.hidden = true;
    const response = await fetch(endpoint + (resume && recovery ? "&recovery=" + encodeURIComponent(recovery) : ""), {cache: 'no-store', credentials: 'same-origin'});
    if (!response.ok) {
      const prerequisites = {
        B2_OWNER_ENROLLMENT_OR_RECOVERY_REQUIRED: fa ? 'ثبت یا تأیید Windows Hello مالک در پروفایل محلی B2 کامل نیست، یا بازیابی لازم است. هیچ ثبت شخصی انجام نشده است.' : 'Die Windows-Hello-Einrichtung des Eigentümers im lokalen B2-Profil ist unvollständig oder eine Wiederherstellung ist erforderlich. Keine Person wurde gespeichert.',
        FAMILY_CANONICAL_IDENTITY_ENROLLMENT_REQUIRED: fa ? 'پایگاه هویت این استقرار هنوز ثبت و تأیید نشده است. ابتدا enrollment قانونی Identity و اتصال مستقل Witness باید تکمیل شود؛ ثبت شخص فعلاً غیرفعال است.' : 'Die Identity-Datenbank dieser Installation ist noch nicht freigegeben. Zuerst sind die geregelte Identity-Einrichtung und unabhängige Witness-Bindung erforderlich.',
        FAMILY_KERNEL_KEY_ENROLLMENT_REQUIRED: fa ? 'کلید حفاظت‌شدهٔ Kernel موجود نیست. ثبت کنترل‌شدهٔ کلید با مسیر تأییدشدهٔ مالک لازم است؛ کلید جایگزین خودکار ساخته نمی‌شود.' : 'Der geschützte Kernel-Schlüssel fehlt. Die freigegebene Eigentümer-Einrichtung ist erforderlich; kein automatischer Ersatz.',
        FAMILY_IDENTITY_KEY_ENROLLMENT_REQUIRED: fa ? 'کلید حفاظت‌شدهٔ Identity موجود نیست. ثبت کنترل‌شده با مسیر تأییدشدهٔ مالک لازم است.' : 'Der geschützte Identity-Schlüssel fehlt. Die freigegebene Eigentümer-Einrichtung ist erforderlich.',
        FAMILY_ACCEPTED_DEPLOYMENT_BINDING_REQUIRED: fa ? 'فایل binding تأییدشدهٔ همین استقرار موجود نیست. پس از تأیید منابع و مجوزها باید از مسیر موجود متصل شود.' : 'Die freigegebene Betriebsbindung dieser Installation fehlt. Sie muss nach Prüfung der Quellen und Freigaben angebunden werden.',
        FAMILY_ACCEPTED_RUNTIME_PORTS_REQUIRED: fa ? 'فایل‌های محلی به‌تنهایی مجوز نیستند. اتصال پذیرفته‌شدهٔ Kernel، Identity و Custodian/Witness هنوز لازم است.' : 'Lokale Dateien allein sind keine Freigabe. Die akzeptierte Kernel-, Identity- und Custodian/Witness-Verbindung ist erforderlich.'
      };
      const prerequisite = response.headers.get('X-Family-Blocker');
      if (response.status === 503 && Object.hasOwn(prerequisites, prerequisite)) {
        unavailable();
        status.textContent = prerequisites[prerequisite];
        return;
      }
      let missingRuntime = response.headers.get('X-Family-Blocker') === 'FAMILY_RUNTIME_BINDING_REQUIRED';
      if (response.status === 503 && !missingRuntime) {
        try { missingRuntime = (await response.json()).detail === 'FAMILY_AUTHORIZED_RUNTIME_UNAVAILABLE'; }
        catch (_) { /* Keep an unknown failure fail-closed. */ }
      }
      if (response.status === 503 && missingRuntime) {
        unavailable();
        status.textContent = fa
          ? 'ثبت و خواندن اشخاص غیرفعال است: اتصال تأییدشدهٔ هویت و مجوز مالک به برنامه متصل نشده است. ابتدا binding عملیاتی و تأییدهای امنیتی همان استقرار باید تکمیل شوند.'
          : 'Personen sind nicht verfügbar: Die freigegebene Identity-Verbindung mit Eigentümerautorisierung ist nicht angebunden. Zuerst sind die Betriebsbindung und Sicherheitsfreigaben dieser Installation erforderlich.';
        return;
      }
      if (response.status === 409) {
        const error = await response.json();
        if (error.detail === 'FAMILY_READ_RECONCILIATION_REQUIRED' && typeof error.transaction_id === 'string') {
          unavailable();
          recovery = error.transaction_id;
          recover.hidden = false;
          status.textContent = fa ? 'خواندن به زمان بیشتری برای تأیید نیاز دارد. با دکمه زیر همان درخواست را تکمیل کنید؛ ثبت شخص را تکرار نکنید.'
            : 'Lesebestätigung benötigt mehr Zeit. Vorherigen Lesevorgang unten abschließen; Person nicht erneut speichern.';
          return;
        }
      }
      throw new Error('Family unavailable');
    }
    recovery = null;
    const data = await response.json();
    if (data.case_id !== root.dataset.caseId || String(data.tax_year) !== root.dataset.taxYear
        || data.run_id !== root.dataset.runId || !Array.isArray(data.people)
        || !Array.isArray(data.relationships)) throw new Error('Family scope mismatch');
    for (const key of ['subject_a_id','subject_b_id']) {
      const select = relationshipForm.elements.namedItem(key);
      const selected = select.value;
      select.replaceChildren(new Option('—',''));
      for (const person of data.people) select.add(new Option((person.name || person.person_id) + ' · ' + person.person_id,person.person_id));
      select.value = data.people.some(p => p.person_id === selected) ? selected : '';
    }
    const year=Number(root.dataset.taxYear);
    relationshipForm.elements.namedItem('valid_from').min=year+'-01-01';
    relationshipForm.elements.namedItem('valid_from').max=year+'-12-31';
    relationshipForm.elements.namedItem('valid_to_exclusive').min=year+'-01-02';
    relationshipForm.elements.namedItem('valid_to_exclusive').max=(year+1)+'-01-01';
    const history=root.querySelector('#family-terminal-history');
    if (history) {
      history.replaceChildren();
      for (const work of data.terminal_workflows || []) {
        if (work.status==='TERMINAL_ABORTED') history.append(text('p', (fa ? 'عملیات قبلی با حفظ تاریخچه، ناموفق و پایان‌یافته است: ' : 'Vorheriger Vorgang mit erhaltener Historie beendet (abgebrochen): ') + work.workflow_id));
      }
    }
    people.replaceChildren();
    for (const person of data.people) {
      const card = text('article', '');
      card.className = 'family-person';
      const info = text('div', '');
      info.append(text('strong', person.name || person.person_id),
        text('small', person.person_id + ' · ' + (labels[person.role] || person.role)),
        text('small', person.attributes.birth_date || ''));
      card.append(info);
      if (data.writes_available && !pendingWork.length) {
        const edit = text('button', fa ? 'اصلاح با حفظ شناسه' : 'Mit gleicher ID korrigieren');
        edit.type = 'button';
        edit.addEventListener('click', () => open(person));
        card.append(edit);
      }
      people.append(card);
    }
    if (!data.people.length) people.append(text('p', fa ? 'شخص مرتبطی ثبت نشده است.' : 'Keine zugeordnete Person.'));
    relationships.replaceChildren();
    for (const relation of data.relationships) {
      relationships.append(text('p', (fa ? 'ازدواج: ' : 'Ehe: ') + relation.subject_a_id + ' ↔ '
        + relation.subject_b_id + (fa ? ' · اعتبار در پرونده از ' : ' · im Fall gültig ab ') + relation.valid_from));
      if (data.relationship_writes_available) {
        const edit = text('button', fa ? 'اصلاح اعتبار رابطه با حفظ تاریخچه' : 'Gültigkeit mit Historie korrigieren');
        edit.type = 'button';
        edit.addEventListener('click', () => {
          for (const name of ['relationship_id','subject_a_id','subject_b_id','valid_from','valid_to_exclusive']) {
            relationshipForm.elements.namedItem(name).value = relation[name] || '';
          }
          relationshipForm.elements.namedItem('valid_from').focus();
        });
        relationships.append(edit);
      }

    }
    if (data.primary_taxpayer_binding_required) {
      const roles = form.elements.namedItem('role');
      roles.querySelector('[value="PRIMARY_TAXPAYER"]').disabled = true;
      if (roles.value === 'PRIMARY_TAXPAYER') roles.value = '';
    }
    add.disabled = !data.writes_available || !!pendingWork.length;
    relationshipForm.hidden = !data.relationship_writes_available;
    if (primaryForm) {
      primaryForm.hidden = !data.primary_association_available;
      const choices = primaryForm.elements.namedItem('binding_id');
      choices.replaceChildren(text('option', '—'));
      choices.options[0].value = '';
      primaryForm.elements.namedItem('person_id').value = '';
      for (const person of data.people) {
        const option = text('option', (person.name || person.person_id) + ' · ' + (labels[person.role] || person.role));
        option.value = person.binding_id;
        option.dataset.personId = person.person_id;
        choices.append(option);
      }
    }

    status.textContent = data.writes_available
      ? (fa ? 'اطلاعات پایدار از مسیر Kernel/Identity خوانده شد. هر تغییر به شواهد و مجوز مستقل نیاز دارد.'
        : 'Dauerhafte Daten über Kernel/Identity gelesen. Jede Änderung benötigt Belege und Autorisierung.')
      : (fa ? 'خواندن پایدار فعال است؛ ثبت و اصلاح تا اتصال شواهد و مجوز معتبر غیرفعال است.'
        : 'Dauerhaftes Lesen aktiv; Schreiben bis zur Beleg- und Autorisierungsbindung gesperrt.');
  }
  async function save(command, values) {
    if (busy) return;
    busy = true;
    root.querySelectorAll('button[type="submit"]').forEach(button => button.disabled = true);
    try {
      const body = {action: command, values};
      const canonical = JSON.stringify(body, Object.keys({...body, ...values}).sort());
      const response = await fetch(endpoint, {method: 'POST', credentials: 'same-origin',
        headers: {'Content-Type': 'application/json'}, body: canonical});
      if (response.status === 422) {
        const error=await response.json();
        if (typeof error.detail==='string' && error.detail.startsWith('FAMILY_RELATIONSHIP_')) {
          status.textContent=fa ? 'دو شخص متفاوت از همین پرونده انتخاب کنید و بازهٔ اعتبار را در سال پرونده وارد کنید؛ این تاریخ، تاریخ تاریخی ازدواج نیست. هیچ مجوزی صادر نشد.'
            : 'Zwei verschiedene Personen dieses Falls und eine Gültigkeit im Steuerjahr wählen; nicht das historische Heiratsdatum. Keine Autorisierung wurde erteilt.';
          return;
        }
      }
      if (!response.ok) throw new Error('Family authorization or reconciliation required');
      form.hidden = true;
      await loadPending(); await load();
    } catch (_) { unavailable(); await loadPending().catch(() => {}); }
    finally {
      busy = false;
      root.querySelectorAll('button[type="submit"]').forEach(button => button.disabled = false);
    }
  }
  recover.addEventListener('click', () => load(true).catch(unavailable));
  add.addEventListener('click', () => open(null));
  root.querySelector('#family-cancel').addEventListener('click', () => { form.hidden = true; });
  form.addEventListener('submit', event => {
    event.preventDefault();
    if (!form.reportValidity()) return;
    const values = Object.fromEntries(new FormData(form));
    delete values.church_tax;
    if (!values.person_id) delete values.person_id;
    if (!values.tax_id) delete values.tax_id;
    save(action, values);
  });
  relationshipForm.addEventListener('submit', event => {
    event.preventDefault();
    if (relationshipForm.reportValidity()) {
      const values = Object.fromEntries(new FormData(relationshipForm));
      if (!values.subject_a_id || values.subject_a_id===values.subject_b_id) {
        status.textContent=fa ? 'دو شخص متفاوت از همین پرونده انتخاب کنید.' : 'Zwei verschiedene Personen dieses Falls wählen.';
        return;
      }
      [values.subject_a_id,values.subject_b_id]=[values.subject_a_id,values.subject_b_id].sort();
      const command = values.relationship_id ? 'relationship_correct' : 'relationship';
      if (!values.relationship_id) delete values.relationship_id;
      save(command, values);
    }
  });
  if (primaryForm) {
    primaryForm.elements.namedItem('binding_id').addEventListener('change', event => {
      primaryForm.elements.namedItem('person_id').value = event.target.selectedOptions[0]?.dataset.personId || '';
    });
    primaryForm.elements.namedItem('action').addEventListener('change', event => {
      const replacement = primaryForm.elements.namedItem('replacement_role');
      replacement.required = event.target.value === 'REMOVE' || event.target.value === 'REASSIGN';
      if (event.target.value === 'CREATE') replacement.value = '';
    });
    primaryForm.addEventListener('submit', event => {
      event.preventDefault();
      if (primaryForm.reportValidity()) save('primary_association', Object.fromEntries(new FormData(primaryForm)));
    });
  }
  loadPending().then(() => load()).catch(unavailable);
})();
