async function saveActive() {
  const [t] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (t) await chrome.storage.session.set({ activeIdx: t.index, activeWin: t.windowId });
}
chrome.tabs.onActivated.addListener(saveActive);
chrome.tabs.onMoved.addListener(saveActive);
chrome.tabs.onRemoved.addListener(saveActive);
chrome.windows.onFocusChanged.addListener(saveActive);
saveActive();

chrome.tabs.onCreated.addListener(async (tab) => {
  const { activeIdx, activeWin } = await chrome.storage.session.get(["activeIdx", "activeWin"]);
  if (typeof activeIdx === "number" && tab.windowId === activeWin && tab.index > activeIdx + 1) {
    await chrome.tabs.move(tab.id, { index: activeIdx + 1 });
  }
});
