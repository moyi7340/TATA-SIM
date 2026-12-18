// Loaded in <head> so the first painted frame already has the chosen palette.
const TataAppearance = (() => {
  const key = 'tatasim.appearance'
  const choices = {light: '白色', dark: '黑色', system: '跟随系统'}
  const valid = value => typeof value === 'string' &&
    Object.prototype.hasOwnProperty.call(choices, value)
  const root = document.documentElement
  const system = matchMedia('(prefers-color-scheme: dark)')
  const toolbar = document.querySelector('meta[name="theme-color"]')
  const paths = {
    light: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M4.93 4.93l1.41 1.41m11.32 11.32 1.41 1.41M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41"/>',
    dark: '<path d="M20.8 13.55A9 9 0 0 1 10.45 3.2a9 9 0 1 0 10.35 10.35Z"/><path d="M18 3v5m-2.5-2.5h5"/>',
    system: '<circle cx="12" cy="12" r="9"/><path fill="currentColor" stroke="none" d="M12 3a9 9 0 0 1 0 18Z"/>',
    check: '<path d="m5.5 12.5 4.5 4.3 8.8-9.6" stroke-width="2.8"/>',
  }
  function icon(kind) {
    return '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'+paths[kind]+'</svg>'
  }
  let mode = 'system'
  try {
    const saved = localStorage.getItem(key)
    if (valid(saved)) mode = saved
    else if (valid(window.tataInitialAppearance)) mode = window.tataInitialAppearance
  } catch {
    if (valid(window.tataInitialAppearance)) mode = window.tataInitialAppearance
  }

  function apply() {
    const current = mode === 'system' ? (system.matches ? 'dark' : 'light') : mode
    root.dataset.appearance = mode
    root.dataset.theme = current
    root.style.colorScheme = current
    if (toolbar) toolbar.content = current === 'dark' ? '#000000' : '#f5f7fa'
    document.querySelectorAll('[name="appearance"]').forEach(input => {
      if (input.tagName === 'SELECT') input.value = mode
      else input.checked = input.value === mode
    })
    for (const label of document.querySelectorAll('[data-current-theme]')) {
      label.innerHTML = currentLabel()
    }
    for (const label of document.querySelectorAll('[data-appearance-icon]')) {
      label.innerHTML = icon(mode)
      label.parentElement.title = '外观 · ' + choices[mode]
    }
  }
  function currentLabel() {
    const current = root.dataset.theme
    return icon(current) + '当前为' + choices[current]
  }
  function choose(value) {
    if (!valid(value) || value === mode) return
    mode = value
    apply()
    try { localStorage.setItem(key, mode) } catch {}
    // The Mac app intentionally has an ephemeral WebKit data store.
    try { window.webkit?.messageHandlers?.tataAppearance?.postMessage(mode) } catch {}
  }
  apply()
  const systemChanged = () => { if (mode === 'system') apply() }
  if (system.addEventListener) system.addEventListener('change', systemChanged)
  else system.addListener(systemChanged)
  document.addEventListener('change', event => {
    if (event.target.matches('select[name="appearance"],input[type="radio"][name="appearance"]'))
      choose(event.target.value)
  })
  window.addEventListener('storage', event => {
    if ((event.key === key || event.key === null) &&
        (event.newValue === null || valid(event.newValue))) {
      mode = event.newValue || 'system'
      apply()
    }
  })
  window.addEventListener('pageshow', apply)

  function quick() {
    const options = Object.entries(choices).map(([key, name]) =>
      '<option value="'+key+'"'+(mode === key ? ' selected' : '')+'>'+name+'</option>').join('')
    return '<label class="appearance-quick" title="外观 · '+choices[mode]+'">'+
      '<span data-appearance-icon>'+icon(mode)+'</span>'+
      '<select name="appearance" aria-label="切换外观">'+options+'</select></label>'
  }

  // The preview depicts the SIM card and message list, with no user data.
  function preview(style) {
    const half = palette => '<span class="preview-slice '+palette+'">'+
      '<span class="preview-screen"><span class="mini-tabs"><i></i><i></i></span>'+
      '<span class="mini-sim"><i></i><svg viewBox="0 0 130 36" preserveAspectRatio="none">'+
      Array.from({length:9},(_,n) => '<path d="M32 '+(42+n*2)+' Q64 '+(24-n*4)+' 99 '+(23-n)+' T145 '+(3+n*2)+'"/>').join('')+
      '</svg></span><span class="mini-message"></span><span class="mini-message"></span>'+
      '</span></span>'
    return '<span aria-hidden="true" class="preview preview-'+style+'">'+
      (style === 'system' ? half('light')+half('dark') : half(style))+
      '<span class="theme-tick">'+icon('check')+'</span></span>'
  }
  function panel() {
    const radios = Object.entries(choices).map(([key,name]) =>
      '<label class="appearance-option"><input type="radio" name="appearance" value="'+key+'"'+
      (mode === key ? ' checked' : '')+'>'+preview(key)+
      '<span class="appearance-name">'+icon(key)+name+'</span></label>').join('')
    return '<section class="card appearance-panel"><div class="between">'+
      '<h2 id="appearance-title">外观</h2>'+
      '<small data-current-theme aria-live="polite">'+currentLabel()+'</small></div>'+
      '<div class="appearance-options" role="radiogroup" aria-labelledby="appearance-title">'+radios+
      '</div></section>'
  }
  return {quick, panel}
})()
