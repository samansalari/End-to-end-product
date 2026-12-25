import * as T from './three.module.js';

const ui = document.querySelector('main');
const [night, daylight, signal] = ui.dataset.colors.split(',');
const game = ui.dataset.mode === 'game';
const button = document.querySelector('button');
const status = document.querySelector('output');
const scene = new T.Scene();
scene.background = new T.Color(night);
const camera = new T.PerspectiveCamera(39, 1, 0.1, 60);
camera.position.z = 10;
const renderer = new T.WebGLRenderer({antialias:true, canvas:document.querySelector('canvas')});
renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
function resize() {
  camera.aspect = innerWidth / innerHeight;
  camera.position.z = 10 / Math.min(1, camera.aspect);
  camera.updateProjectionMatrix();
  renderer.setSize(innerWidth, innerHeight);
}
resize();
window.addEventListener('resize', resize);
scene.add(new T.HemisphereLight(0xffffff, 0x9d93bb, 2));
const sun = new T.DirectionalLight(0xfff3c5, 3.5);
sun.position.set(3, 5, 4);
scene.add(sun);
const wheel = new T.Group();
scene.add(wheel);
const metal = new T.MeshStandardMaterial({color:daylight, metalness:0.32, roughness:0.28});
const lamp = new T.MeshStandardMaterial({color:signal, emissive:signal, emissiveIntensity:0.36});
const stones = [];
const total = Math.max(6, Number(ui.dataset.count));
const mesh = (geometry, material) => {
  const item = new T.Mesh(geometry, material);
  wheel.add(item);
  return item;
};
const axis = mesh(new T.TorusKnotGeometry(0.8, 0.22, 128, 14), game ? metal : lamp);
mesh(new T.TorusGeometry(2.25, 0.025, 10, 96), metal);
for (let i=0; i<total; ++i) {
  const a = i * Math.PI * 2 / total;
  const stone = mesh(new T.IcosahedronGeometry(Math.min(0.35, 5/total), 0), metal);
  stone.position.set(2.25*Math.sin(a), 2.25*Math.cos(a), 0);
  stone.rotation.y = a;
  stones.push(stone);
}
let play = !game, count = 0, deadline = 0;
function update() {
  if (!game) {
    button.textContent = play ? 'Pause' : 'Rotate';
    return;
  }
  stones.forEach((o,i) => {o.material = i === count && play ? lamp : metal;});
  button.textContent = play ? 'Restart' : 'Start';
  status.textContent = play ? count + ' / ' + total : 'Tap the glowing stone';
}
update();
button.onclick = () => {
  play = game || !play;
  count = 0;
  deadline = performance.now() + total * 2600;
  update();
};
const ray = new T.Raycaster();
renderer.domElement.onpointerdown = event => {
  if (!play || !game || performance.now() >= deadline) return;
  ray.setFromCamera(new T.Vector2(event.clientX/innerWidth*2-1, 1-event.clientY/innerHeight*2), camera);
  if (ray.intersectObjects(stones)[0]?.object === stones[count]) {
    count++;
    if (count === total) play = false;
    update();
    if (!play) status.textContent = 'Orbit complete';
  }
};
let last = 0;
renderer.setAnimationLoop(now => {
  const dt = Math.min(0.06, (now-last)/1000);
  last = now;
  if (game && play && now >= deadline) {
    play = false;
    update();
    status.textContent = 'Time expired';
  }
  if (play) {
    axis.rotation.y += dt * 0.62;
    wheel.rotation.z += dt * (game ? 0.18 : 0.27);
    if (!game) wheel.rotation.x = Math.sin(wheel.rotation.z) * 0.95;
    else status.textContent = count + ' / ' + total + ' · ' + Math.ceil((deadline-now)/1000) + 's';
  }
  renderer.render(scene, camera);
});
