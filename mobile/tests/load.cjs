const fs = require("node:fs"), path = require("node:path"), ts = require("typescript");
function loader(transport = fetch, overrides = {}) {
  const cache = new Map();
  function load(file) {
    const filename = path.resolve(__dirname, "../src", file.endsWith(".ts") ? file : file + ".ts");
    if (cache.has(filename)) return cache.get(filename).exports;
    const module = { exports: {} }; cache.set(filename, module);
    const localRequire = name => name.startsWith(".") ? load(path.relative(path.resolve(__dirname, "../src"), path.resolve(path.dirname(filename), name))) : overrides[name] || require(name);
    new Function("module", "exports", "require", "fetch", "__DEV__", ts.transpileModule(fs.readFileSync(filename, "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, esModuleInterop: true } }).outputText)(module, module.exports, localRequire, transport, true);
    return module.exports;
  }
  return load;
}

module.exports = loader;
