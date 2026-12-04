// Everything the garage page needs from three.js, bundled into public/vendor/three-garage.js
// by `npm run build:three`. The WebGPU renderer falls back to WebGL2 on its own.
export * from 'three/webgpu';
export { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
export { DRACOLoader } from 'three/addons/loaders/DRACOLoader.js';
