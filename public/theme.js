try {
  if (localStorage.getItem('stockwise-theme') === 'light') document.documentElement.dataset.theme = 'light'
} catch {
  // Storage can be disabled by browser privacy settings.
}
