// Synthetic L1 string-array obfuscated fixture for offline regression tests only.
var _0xabc = ["hello", "world", "sign", "nonce"];
function _0xdec(i) {
  return _0xabc[i];
}
function buildPayload(v) {
  var k = _0xdec(2);
  var n = _0xdec(3);
  return _0xdec(0) + "-" + _0xdec(1) + ":" + k + "=" + v + "&" + n + "=1";
}
module.exports = { buildPayload: buildPayload };
