// No browser or robot: exercise the actual controllerData function with XR mocks.
const fs = require('fs');
const vm = require('vm');
const path = require('path');
const assert = require('assert/strict');
const script = path.resolve(__dirname, '../../examples/hei_rebot_lift/VR_mujoco_ik/telegrip/web-ui/vr_app.js');
const scene = {frame: {getPose: () => null}, renderer: {xr: {getReferenceSpace: () => ({})}}};
const context = vm.createContext({
  document: {querySelector: () => scene, addEventListener: () => {}},
  AFRAME: {registerComponent: () => {}}, THREE: {MathUtils: {radToDeg: x => x * 180 / Math.PI}},
  hand: {object3D: {visible: true, position: {x: 1, y: 2, z: 3},
    rotation: {x: 0, y: 0, z: 0}, quaternion: {x: 0, y: 0, z: 0, w: 1}}}
});
vm.runInContext(fs.readFileSync(script, 'utf8'), context);
const data = () => vm.runInContext("controllerData(hand, 'left', {grip:false})", context);
assert.equal(data().tracked, false);
assert.equal(data().position, null);
vm.runInContext("state.xrSession = {inputSources:[{handedness:'left',gripSpace:{}}]}", context);
assert.equal(data().tracked, false);
scene.frame.getPose = () => ({});
assert.equal(data().tracked, true);
assert.equal(data().position.x, 1);
context.hand.object3D.visible = false;
assert.equal(data().tracked, false);
console.log('PASS: absent, lost, tracked, hidden controller states');
