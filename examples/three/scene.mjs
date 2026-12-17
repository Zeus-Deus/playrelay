import * as T from "./three.webgpu.js";

export async function buildScene(stations) {
  const renderer = new T.WebGPURenderer({ forceWebGL: location.search === "?webgl" });
  await renderer.init();
  const gpu = renderer.backend.isWebGPUBackend && renderer.backend.device;
  document.body.prepend(renderer.domElement);
  const scene = new T.Scene();
  scene.background = new T.Color(0x111730);
  const camera = new T.OrthographicCamera(-8, 8, 5, -5, .1, 100);
  camera.position.set(0, 17, 15);
  camera.lookAt(0, 0, 0);
  camera.updateMatrixWorld();
  const fit = () => {
    const aspect = innerWidth / innerHeight;
    const h = Math.max(5.15, 7.6 / aspect);
    Object.assign(camera, { left: -h * aspect, right: h * aspect, top: h, bottom: -h });
    camera.updateProjectionMatrix();
    renderer.setPixelRatio(Math.min(1.5, devicePixelRatio));
    renderer.setSize(innerWidth, innerHeight);
  };
  window.addEventListener("resize", fit);
  fit();
  const sun = new T.DirectionalLight(0xffead6, 2.2);
  sun.position.set(-5, 10, 4);
  scene.add(sun, new T.HemisphereLight(0xd6e5ff, 0xb290ff, 1.8));
  function mesh(parent, geometry, color, x, y, z, lit = true) {
    const Material = lit ? T.MeshLambertMaterial : T.MeshBasicMaterial;
    const object = new T.Mesh(geometry, new Material({ color }));
    object.position.set(x, y, z);
    parent.add(object);
    return object;
  }
  const ring = (parent, radius, width, color, y) => {
    const object = mesh(parent, new T.RingGeometry(radius - width, radius, 48), color, 0, y, 0, false);
    object.rotation.x = -Math.PI / 2;
    return object;
  };
  const points = [];
  for (let i = 0; i < 700; i++) points.push(17 * Math.sin(i * 123), -3 - i % 4, 17 * Math.sin(i * 38));
  const stars = new T.BufferGeometry();
  stars.setAttribute("position", new T.Float32BufferAttribute(points, 3));
  scene.add(new T.Points(stars, new T.PointsMaterial({ size: 1.5, color: 0x64719c })));

  // Chamfered landing deck, with a luminous seam and painted lines between stops.
  const shape = new T.Shape();
  for (const [x, y] of [[-5.3,-4],[5.3,-4],[6.5,-2.8],[6.5,2.8],[5.3,4],[-5.3,4],[-6.5,2.8],[-6.5,-2.8]]) {
    if (x === -5.3 && y === -4) shape.moveTo(x, y); else shape.lineTo(x, y);
  }
  shape.closePath();
  for (const [height, depth, color] of [[-.48, .24, 0x1e2947], [-.21, .03, 0x5485be], [-.15, .12, 0x233555]]) {
    const deck = mesh(scene, new T.ExtrudeGeometry(shape, { depth, bevelThickness: .025,
      bevelSize: .025, bevelSegments: 1 }), color, 0, height, 0);
    deck.rotation.x = -Math.PI / 2;
  }
  const grid = new T.GridHelper(12, 24, 0x395372, 0x344c6c);
  grid.scale.z = .6;
  scene.add(grid);
  for (let i = 0; i < stations.length; i++) {
    const a = stations[i], b = stations[(i + 1) % stations.length];
    const line = new T.BufferGeometry().setFromPoints([
      new T.Vector3(a.x, .012, a.y), new T.Vector3(b.x, .012, b.y),
    ]);
    const path = new T.Line(line, new T.LineDashedMaterial({ color: 0x87a5ca, dashSize: .21, gapSize: .14 }));
    path.computeLineDistances();
    scene.add(path);
  }
  const beacon = stations.map(node => {
    const group = new T.Group();
    group.position.set(node.x, 0, node.y);
    scene.add(group);
    ring(group, 1.15, .025, 0x7d93ae, .03);
    mesh(group, new T.CylinderGeometry(.76, .9, .18, 12), 0x121e3d, 0, .13, 0);
    const border = ring(group, .7, .07, 0xffae6d, .24);
    mesh(group, new T.CylinderGeometry(.36, .51, .21, 12), 0x536e9d, 0, .33, 0);
    const cargo = mesh(group, node.id === "port" ? new T.TorusGeometry(.35,.085,6,24)
      : new T.OctahedronGeometry(.4), 0xffab5c, 0, .88, 0);
    const label = document.createElement("span");
    label.className = "marker";
    document.body.append(label);
    const anchor = new T.Vector3();
    return time => {
      cargo.position.y = .94 + .07 * Math.sin(time * 3 + node.x);
      cargo.rotation.y = time * 1.5;
      cargo.material.color.set(node.active ? 0x55ffcb : 0xffab5c);
      border.material.color.copy(cargo.material.color);
      label.classList.toggle("lit", node.active);
      label.textContent = node.id + (node.active ? " ✓" : "");
      anchor.set(node.x, 1.73, node.y).project(camera);
      label.style.left = `${50 + 50 * anchor.x}%`;
      label.style.top = `${50 - 50 * anchor.y}%`;
    };
  });

  const craft = new T.Group();
  scene.add(craft);
  const hull = mesh(craft, new T.SphereGeometry(.4, 16, 10), 0xff5746, 0, 0, 0);
  hull.scale.set(.86, .8, 1.32);
  mesh(craft, new T.SphereGeometry(.25, 16, 8), 0x15294d, 0, .17, -.12);
  for (const side of [-1, 1]) {
    mesh(craft, new T.BoxGeometry(.23,.18,.65), 0xffe6c6, side * .36, 0, .03);
    mesh(craft, new T.ConeGeometry(.095,.32,8), 0x63ffe1, side * .36, 0, .5, false).rotation.x = Math.PI / 2;
  }
  const shadow = mesh(scene, new T.CircleGeometry(.52, 32), 0x132243, 0, .04, 0, false);
  shadow.rotation.x = -Math.PI / 2;
  return {
    backend: gpu ? "webgpu" : "webgl2", revision: T.REVISION,
    architecture: gpu?.adapterInfo?.architecture || "unreported",
    draw(ship, time) {
      const dx = ship.x - craft.position.x, dy = ship.y - craft.position.z;
      if (dx || dy) craft.rotation.y = Math.atan2(-dx, -dy);
      craft.position.set(ship.x, .86 + .07 * Math.sin(4 * time), ship.y);
      shadow.position.set(ship.x, .04, ship.y);
      for (const update of beacon) update(time);
      renderer.render(scene, camera);
    },
  };
}
