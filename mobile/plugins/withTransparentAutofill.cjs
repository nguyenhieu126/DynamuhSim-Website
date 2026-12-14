const { withAndroidStyles } = require("expo/config-plugins");

module.exports = function withTransparentAutofill(config) {
  return withAndroidStyles(config, (mod) => {
    const theme = mod.modResults.resources.style?.find((style) => style.$.name === "AppTheme");
    if (!theme) throw new Error("PBL6 Android AppTheme is missing.");
    const name = "android:autofilledHighlight";
    theme.item = [
      ...(theme.item ?? []).filter((item) => item.$.name !== name),
      { $: { name }, _: "@android:color/transparent" },
    ];
    return mod;
  });
};
