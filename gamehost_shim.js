// Preloaded by IFL Gamehost with `node -r gamehost_shim.js server.js`.
//
// A windowless child process on Windows cannot be sent Ctrl+C, so Gamehost
// asks a server to shut down by writing "stop" to its stdin (or by closing
// stdin, which happens if Gamehost itself goes away). Either one runs the
// server's own SIGINT handler, which saves the league before exiting.
'use strict';
let done = false;
let buf = '';
function stop() {
  if (done) return;
  done = true;
  if (process.listenerCount('SIGINT') > 0) process.emit('SIGINT');
  else process.exit(0);
}
process.stdin.setEncoding('utf8');
process.stdin.on('data', chunk => {
  buf = (buf + chunk).slice(-200);
  if (/(^|\n)stop\r?\n/.test(buf)) stop();
});
process.stdin.on('end', stop);
process.stdin.on('error', () => {});
