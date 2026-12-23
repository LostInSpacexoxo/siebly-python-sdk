// Preload in real Node sidecars. The offline checks only need inbound loopback HTTP.
const net = require("node:net");
net.Socket.prototype.connect = function () {
  throw new Error("Outbound sockets disabled in offline bridge tests");
};
require("node:module").syncBuiltinESMExports();
