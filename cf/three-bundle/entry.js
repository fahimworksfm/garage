// One file for the page: three.js r187 (WebGPU renderer, which falls back to WebGL 2 by itself) and the glTF loaders.
import * as THREE from 'three/webgpu';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { DRACOLoader } from 'three/addons/loaders/DRACOLoader.js';
window.THREE = Object.assign({}, THREE, { GLTFLoader, DRACOLoader });
