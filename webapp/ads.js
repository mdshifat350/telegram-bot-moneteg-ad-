// Monetag Rewarded Interstitial (zone 12393396)
// Ad shesh hole resolve, ad na ashle / block hole reject (tokhon video dewa hoy na).
window.showAd = function () {
  if (typeof window.show_12393396 !== "function") {
    return Promise.reject(new Error("ad sdk not loaded"));
  }
  return window.show_12393396();
};
