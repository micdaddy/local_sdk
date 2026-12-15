document.getElementById('openBtn').addEventListener('click', () => {
  chrome.tabs.create({ url: 'file:///E:/_LOCAL_AI_SDK/pokemarket.html' });
});
document.getElementById('refBtn').addEventListener('click', () => {
  chrome.tabs.create({ url: 'pokemarket://refresh' });
  window.close();
});
