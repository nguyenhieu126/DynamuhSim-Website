const path = require('node:path');
const { getDefaultConfig } = require('expo/metro-config');

const config = getDefaultConfig(__dirname);
const escape = value => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
// Match absolute paths (watcher) and relative paths (crawler), including children.
// Android's Gradle/CMake outputs are not JavaScript application sources.
const generated = ['android', 'ios', 'dist', 'web-build'].flatMap(folder => [
  new RegExp(`^${escape(path.join(__dirname, folder))}(?:[/\\\\].*)?$`),
  new RegExp(`^${folder}(?:[/\\\\].*)?$`),
]);
const existing = config.resolver.blockList;
config.resolver.blockList = [
  ...(Array.isArray(existing) ? existing : existing ? [existing] : []),
  ...generated,
  /[/\\]node_modules[/\\].*[/\\](?:android|ios)[/\\](?:build|\.cxx|\.gradle)(?:[/\\].*)?$/,
];

module.exports = config;
