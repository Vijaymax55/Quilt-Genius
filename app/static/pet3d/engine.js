/* Quilt study pet: 3D companion engine (Three.js), adapted from the "3D Study Pet" build.
   Loaded by /static/pet3d/pet.html inside a same-origin iframe; driven by app/static/js/companion.js.
   Modes (?mode=): room | solo | still. Other params: pet, name, mood, theme, x, fit, wander=0, tap=parent, sound=1.
   Species: cat, puppy (dog), bunny (rabbit), robot (bot), owl, panda. */
(function () {
      'use strict';
      /* Quilt: room = the full study room (pet page); solo = the pet alone on a transparent floor (learning lane,
         stages); still = solo, frozen in one expression (used to render thumbnails). Parent pages drive it with
         postMessage({ type: 'quilt-pet', action, value }) from the same origin; it answers with { type: 'quilt-pet', event }. */
      var Q = new URLSearchParams(location.search);
      var MODE = Q.get('mode') === 'solo' || Q.get('mode') === 'still' ? Q.get('mode') : 'room';
      var SOLO = MODE !== 'room', STILL = MODE === 'still';
      var NAME = (Q.get('name') || '').slice(0, 20);
      var WANDER = Q.get('wander') !== '0' && !STILL, HELD = false, ZONE = null, running = true;
      var TAP_PARENT = Q.get('tap') === 'parent';
      function post(msg) {
        if (window.parent === window) return;
        msg.type = 'quilt-pet';
        try { window.parent.postMessage(msg, location.origin); } catch (e) { /* parent gone */ }
      }
      window.addEventListener('error', function (e) { post({ event: 'error', message: String(e.message || 'error') }); });

      var reducedMotion = STILL || Q.get('reduce') === '1' ||
        (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
      var clamp = function (v, a, b) { return Math.max(a, Math.min(b, v)); };
      var lerp = function (a, b, t) { return a + (b - a) * t; };
      var rand = function (a, b) { return a + Math.random() * (b - a); };
      var pick = function (arr) { return arr[Math.floor(Math.random() * arr.length)]; };
      function angleLerp(a, b, t) {
        var d = (b - a) % (Math.PI * 2);
        if (d > Math.PI) d -= Math.PI * 2;
        if (d < -Math.PI) d += Math.PI * 2;
        return a + d * t;
      }

      /* ================= renderer / scene ================= */
      var container = document.getElementById('scene');
      var renderer = new THREE.WebGLRenderer({ antialias: true, alpha: SOLO, preserveDrawingBuffer: STILL });
      renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, STILL ? 2 : 1.75));
      if (SOLO) renderer.setClearColor(0x000000, 0);
      renderer.shadowMap.enabled = true;
      renderer.shadowMap.type = THREE.PCFShadowMap;
      renderer.toneMapping = THREE.ACESFilmicToneMapping;
      renderer.toneMappingExposure = 1.2;
      if ('outputColorSpace' in renderer && THREE.SRGBColorSpace) renderer.outputColorSpace = THREE.SRGBColorSpace;
      container.appendChild(renderer.domElement);

      var scene = new THREE.Scene();
      var DAY_BG = new THREE.Color(0x9fd3c7), NIGHT_BG = new THREE.Color(0x172338);
      if (!SOLO) { scene.background = DAY_BG.clone(); scene.fog = new THREE.Fog(0x9fd3c7, 16, 30); }


      var camera = new THREE.PerspectiveCamera(42, 1, 0.1, 80);
      var CAM_HOME = new THREE.Vector3(0.4, 3.9, 8.9);
      var TGT_HOME = new THREE.Vector3(0, 1.15, 0);
      camera.position.copy(CAM_HOME);

      var controls = new THREE.OrbitControls(camera, renderer.domElement);
      controls.target.copy(TGT_HOME);
      controls.enableDamping = true;
      controls.dampingFactor = 0.06;
      controls.enablePan = false;
      controls.minDistance = 5.2;
      controls.maxDistance = 16;
      controls.minPolarAngle = 0.55;
      controls.maxPolarAngle = 1.48;
      controls.minAzimuthAngle = -1.15;
      controls.maxAzimuthAngle = 1.15;
      if (SOLO) controls.enabled = false;

      /* lights */
      var hemi = new THREE.HemisphereLight(0xfff2d9, 0x2c5a54, 1.05);
      scene.add(hemi);
      var sun = new THREE.DirectionalLight(0xffe3b3, 2.1);
      sun.position.set(6, 9, 5);
      sun.castShadow = true;
      sun.shadow.mapSize.set(1024, 1024);
      sun.shadow.camera.left = -8; sun.shadow.camera.right = 8;
      sun.shadow.camera.top = 8; sun.shadow.camera.bottom = -8;
      sun.shadow.camera.near = 2; sun.shadow.camera.far = 26;
      sun.shadow.bias = -0.0004;
      scene.add(sun);
      var rim = new THREE.DirectionalLight(0xbfe8ff, 0.7);
      rim.position.set(-7, 5, -6);
      scene.add(rim);
      var lampLight = new THREE.PointLight(0xffc98a, 14, 9, 1.8);
      lampLight.position.set(4.15, 2.5, -2.7);
      scene.add(lampLight);

      /* ================= helpers ================= */
      function mat(color, rough, extra) {
        var m = new THREE.MeshStandardMaterial(Object.assign({ color: color, roughness: rough == null ? 0.72 : rough, metalness: 0 }, extra || {}));
        m.envMapIntensity = 0.35;
        return m;
      }
      function mesh(geo, material, x, y, z, parent) {
        var m = new THREE.Mesh(geo, material);
        m.position.set(x || 0, y || 0, z || 0);
        m.castShadow = true; m.receiveShadow = true;
        if (parent) parent.add(m);
        return m;
      }
      function ellipsoid(rx, ry, rz, material, x, y, z, parent) {
        var m = mesh(new THREE.SphereGeometry(1, 36, 28), material, x, y, z, parent);
        m.scale.set(rx, ry, rz);
        return m;
      }
      function rbox(w, h, d, material, x, y, z, parent) {
        var geo = THREE.RoundedBoxGeometry ? new THREE.RoundedBoxGeometry(w, h, d, 3, Math.min(w, h, d) * 0.22) : new THREE.BoxGeometry(w, h, d);
        return mesh(geo, material, x, y, z, parent);
      }
      function capsule(r, len, material, x, y, z, parent) {
        return mesh(new THREE.CapsuleGeometry(r, len, 6, 16), material, x, y, z, parent);
      }
      function canvasTex(w, h, draw) {
        var c = document.createElement('canvas'); c.width = w; c.height = h;
        draw(c.getContext('2d'), w, h);
        var t = new THREE.CanvasTexture(c);
        if (THREE.SRGBColorSpace) t.colorSpace = THREE.SRGBColorSpace;
        t.anisotropy = 4;
        return t;
      }

      var PAL = {
        wall: 0x38857a, wallLow: 0x2c6b62, trim: 0xf3e3c2, wood: 0xb07a4a, woodDark: 0x8a5a34,
        teal: 0x17806e, tealDark: 0x0f5f52, coral: 0xf0714f, mustard: 0xf2b544, cream: 0xfff1d6,
        pink: 0xf6a8b8, leaf: 0x3f9e5f, leafDark: 0x2c7a47
      };

      /* ================= room ================= */
      var room = new THREE.Group(); scene.add(room);
      var bedGroup, bowlGroup, bookGroup, skyMat, daySkyTex, nightSkyTex;

      var floorTex = canvasTex(512, 512, function (g, w, h) {
        g.fillStyle = '#c08a55'; g.fillRect(0, 0, w, h);
        var rows = 6;
        for (var i = 0; i < rows; i++) {
          g.fillStyle = i % 2 ? '#bb814e' : '#c8915c';
          g.fillRect(0, i * h / rows, w, h / rows);
          g.fillStyle = 'rgba(90,55,25,.55)';
          g.fillRect(0, i * h / rows, w, 3);
          g.fillRect(((i * 197) % w), i * h / rows, 3, h / rows);
          g.strokeStyle = 'rgba(120,75,35,.25)'; g.lineWidth = 2;
          for (var j = 0; j < 5; j++) {
            g.beginPath();
            var yy = i * h / rows + 12 + j * 14;
            g.moveTo(0, yy); g.bezierCurveTo(w * .3, yy + 5, w * .7, yy - 5, w, yy + 3); g.stroke();
          }
        }
      });
      floorTex.wrapS = floorTex.wrapT = THREE.RepeatWrapping; floorTex.repeat.set(2.4, 2.4);
      var floor = new THREE.Mesh(
        new THREE.CylinderGeometry(6.3, 6.55, 0.4, 64),
        [mat(PAL.woodDark, 0.85), new THREE.MeshStandardMaterial({ map: floorTex, roughness: 0.8 }), mat(PAL.woodDark, 0.9)]
      );
      floor.position.y = -0.2; floor.receiveShadow = true; room.add(floor);
      var floorTrim = mesh(new THREE.TorusGeometry(6.3, 0.09, 12, 80), mat(PAL.trim, 0.6), 0, 0.01, 0, room);
      floorTrim.rotation.x = Math.PI / 2;

      /* rug: concentric rings */
      var rugCols = [0x17806e, 0xf3e3c2, 0xf0714f, 0xf3e3c2, 0x2e6f68];
      var rugR = [2.75, 2.42, 2.1, 1.78, 1.45];
      var rugMeshes = [];
      for (var ri = 0; ri < rugCols.length; ri++) {
        var rug = mesh(new THREE.CircleGeometry(rugR[ri], 56), mat(rugCols[ri], 0.95), 0, 0.012 + ri * 0.004, 0.55, room);
        rug.rotation.x = -Math.PI / 2; rug.castShadow = false; rugMeshes.push(rug);
      }

      /* walls */
      var backWall = mesh(new THREE.BoxGeometry(15, 8, 0.3), mat(PAL.wall, 0.95), 0, 4, -4.9, room);
      backWall.castShadow = false;
      var backLow = mesh(new THREE.BoxGeometry(15, 1.5, 0.36), mat(PAL.wallLow, 0.95), 0, 0.75, -4.88, room);
      backLow.castShadow = false;
      mesh(new THREE.BoxGeometry(15, 0.12, 0.42), mat(PAL.trim, 0.7), 0, 1.55, -4.86, room).castShadow = false;
      var leftWall = mesh(new THREE.BoxGeometry(0.3, 8, 13), mat(0x2a665e, 0.95), -6.6, 4, -0.4, room);
      leftWall.castShadow = false;
      var leftLow = mesh(new THREE.BoxGeometry(0.36, 1.5, 13), mat(PAL.wallLow, 0.95), -6.58, 0.75, -0.4, room);
      leftLow.castShadow = false;

      /* arched window with painted sky */
      (function window_() {
        var g = new THREE.Group(); g.position.set(3.35, 3.55, -4.72); room.add(g);
        var skyTex = canvasTex(384, 512, function (ctx, w, h) {
          var grad = ctx.createLinearGradient(0, 0, 0, h);
          grad.addColorStop(0, '#7ec8e8'); grad.addColorStop(0.55, '#bfe6f2'); grad.addColorStop(1, '#fdf0c8');
          ctx.fillStyle = grad; ctx.fillRect(0, 0, w, h);
          ctx.fillStyle = '#ffd166'; ctx.beginPath(); ctx.arc(w * 0.72, h * 0.24, 44, 0, 7); ctx.fill();
          ctx.fillStyle = 'rgba(255,209,102,.35)'; ctx.beginPath(); ctx.arc(w * 0.72, h * 0.24, 66, 0, 7); ctx.fill();
          ctx.fillStyle = '#ffffff';
          [[0.24, 0.2, 46], [0.4, 0.17, 34], [0.62, 0.42, 38], [0.8, 0.46, 28]].forEach(function (c) {
            ctx.beginPath(); ctx.ellipse(w * c[0], h * c[1], c[2], c[2] * 0.42, 0, 0, 7); ctx.fill();
          });
          ctx.fillStyle = '#5da873'; ctx.beginPath(); ctx.ellipse(w * 0.15, h * 1.02, w * 0.62, h * 0.3, 0, 0, 7); ctx.fill();
          ctx.fillStyle = '#3f8a58'; ctx.beginPath(); ctx.ellipse(w * 0.9, h * 1.05, w * 0.6, h * 0.32, 0, 0, 7); ctx.fill();
        });
        function archShape(w, h) {
          var s = new THREE.Shape();
          s.moveTo(-w / 2, -h / 2); s.lineTo(-w / 2, h / 2 - w / 2);
          s.absarc(0, h / 2 - w / 2, w / 2, Math.PI, 0, true);
          s.lineTo(w / 2, -h / 2); s.closePath();
          return s;
        }
        var frame = mesh(new THREE.ExtrudeGeometry(archShape(2.15, 3.1), { depth: 0.1, bevelEnabled: false }), mat(PAL.trim, 0.6), 0, 0, -0.06, g);
        frame.castShadow = false;
        daySkyTex = skyTex;
        nightSkyTex = canvasTex(384, 512, function (ctx, w, h) {
          var grad = ctx.createLinearGradient(0, 0, 0, h);
          grad.addColorStop(0, '#0b1430'); grad.addColorStop(0.6, '#1d2c58'); grad.addColorStop(1, '#3a3f6e');
          ctx.fillStyle = grad; ctx.fillRect(0, 0, w, h);
          ctx.fillStyle = '#ffffff';
          for (var s = 0; s < 46; s++) { ctx.globalAlpha = 0.35 + Math.random() * 0.6; ctx.fillRect(Math.random() * w, Math.random() * h * 0.7, 2, 2); }
          ctx.globalAlpha = 1;
          ctx.fillStyle = 'rgba(255,236,200,.18)'; ctx.beginPath(); ctx.arc(w * 0.7, h * 0.24, 70, 0, 7); ctx.fill();
          ctx.fillStyle = '#fbefd5'; ctx.beginPath(); ctx.arc(w * 0.7, h * 0.24, 42, 0, 7); ctx.fill();
          ctx.fillStyle = '#0b1430'; ctx.beginPath(); ctx.arc(w * 0.7 + 18, h * 0.24 - 10, 38, 0, 7); ctx.fill();
          ctx.fillStyle = '#223154'; ctx.beginPath(); ctx.ellipse(w * 0.15, h * 1.02, w * 0.62, h * 0.3, 0, 0, 7); ctx.fill();
          ctx.fillStyle = '#18264a'; ctx.beginPath(); ctx.ellipse(w * 0.9, h * 1.05, w * 0.6, h * 0.32, 0, 0, 7); ctx.fill();
        });
        skyMat = new THREE.MeshBasicMaterial({ map: skyTex });
        var sky = new THREE.Mesh(new THREE.ShapeGeometry(archShape(1.88, 2.86)), skyMat);
        sky.position.z = 0.05; g.add(sky);
        mesh(new THREE.BoxGeometry(0.07, 2.7, 0.05), mat(PAL.trim, 0.6), 0, -0.05, 0.09, g).castShadow = false;
        mesh(new THREE.BoxGeometry(1.85, 0.07, 0.05), mat(PAL.trim, 0.6), 0, 0.25, 0.09, g).castShadow = false;
        mesh(new THREE.BoxGeometry(1.85, 0.07, 0.05), mat(PAL.trim, 0.6), 0, -0.85, 0.09, g).castShadow = false;
        rbox(2.4, 0.14, 0.34, mat(PAL.trim, 0.6), 0, -1.62, 0.08, g);
        /* curtains */
        [-1, 1].forEach(function (side) {
          var cur = mesh(new THREE.CylinderGeometry(0.17, 0.24, 2.9, 14), mat(PAL.coral, 0.9), side * 1.18, 0, 0.16, g);
          cur.scale.z = 0.55;
          ellipsoid(0.2, 0.2, 0.14, mat(PAL.mustard, 0.6), side * 1.18, -0.7, 0.2, g);
        });
        var rod = mesh(new THREE.CylinderGeometry(0.035, 0.035, 2.9, 10), mat(PAL.woodDark, 0.5), 0, 1.62, 0.18, g);
        rod.rotation.z = Math.PI / 2;
      })();

      /* string lights */
      (function stringLights() {
        var pts = [];
        for (var i = 0; i <= 40; i++) {
          var t = i / 40, x = -5.6 + t * 8.2;
          pts.push(new THREE.Vector3(x, 5.55 - Math.sin(t * Math.PI) * 0.55, -4.55));
        }
        var wire = mesh(new THREE.TubeGeometry(new THREE.CatmullRomCurve3(pts), 48, 0.014, 6), mat(0x1d3a36, 0.8), 0, 0, 0, room);
        wire.castShadow = false;
        var bulbCols = [0xffd166, 0xf6a8b8, 0x8fe3cf, 0xffb38a];
        for (var j = 1; j < 14; j++) {
          var p = pts[Math.floor(j / 14 * 40)];
          var bulb = ellipsoid(0.075, 0.095, 0.075,
            new THREE.MeshStandardMaterial({ color: bulbCols[j % 4], emissive: bulbCols[j % 4], emissiveIntensity: 1.5, roughness: 0.4 }),
            p.x, p.y - 0.13, p.z, room);
          bulb.castShadow = false;
        }
      })();

      /* poster + clock */
      (function wallDecor() {
        var posterTex = canvasTex(256, 320, function (g, w, h) {
          g.fillStyle = '#fdf3d8'; g.fillRect(0, 0, w, h);
          g.fillStyle = '#173f3d'; g.font = '900 54px Nunito, sans-serif'; g.textAlign = 'center';
          g.fillText('A B C', w / 2, 84);
          g.font = '900 34px Nunito, sans-serif'; g.fillStyle = '#f0714f';
          g.fillText('1 2 3', w / 2, 140);
          g.fillStyle = '#ffd166';
          g.beginPath();
          for (var i = 0; i < 10; i++) {
            var a = -Math.PI / 2 + i * Math.PI / 5, r = i % 2 ? 26 : 58;
            var x = w / 2 + Math.cos(a) * r, y = 228 + Math.sin(a) * r;
            if (i === 0) g.moveTo(x, y); else g.lineTo(x, y);
          }
          g.closePath(); g.fill();
        });
        var poster = mesh(new THREE.BoxGeometry(1.05, 1.32, 0.05), mat(PAL.woodDark, 0.7), -1.55, 3.9, -4.7, room);
        poster.castShadow = false;
        var face = new THREE.Mesh(new THREE.PlaneGeometry(0.94, 1.2), new THREE.MeshStandardMaterial({ map: posterTex, roughness: 0.9 }));
        face.position.set(-1.55, 3.9, -4.66); room.add(face);

        var clock = new THREE.Group(); clock.position.set(0.35, 4.35, -4.7); room.add(clock);
        var rimC = mesh(new THREE.CylinderGeometry(0.42, 0.42, 0.08, 36), mat(PAL.coral, 0.55), 0, 0, 0, clock);
        rimC.rotation.x = Math.PI / 2;
        var dial = mesh(new THREE.CylinderGeometry(0.36, 0.36, 0.09, 36), mat(0xfffaf0, 0.6), 0, 0, 0.005, clock);
        dial.rotation.x = Math.PI / 2;
        for (var i = 0; i < 12; i++) {
          var a = i / 12 * Math.PI * 2;
          ellipsoid(0.022, 0.022, 0.012, mat(0x33413c, 0.6), Math.sin(a) * 0.29, Math.cos(a) * 0.29, 0.06, clock).castShadow = false;
        }
        var hourH = rbox(0.045, 0.2, 0.02, mat(0x33413c, 0.5), 0, 0.06, 0.065, clock);
        hourH.rotation.z = -0.9; hourH.geometry.translate(0, 0, 0);
        var minH = rbox(0.035, 0.3, 0.02, mat(0x33413c, 0.5), 0.05, 0.1, 0.07, clock);
        minH.rotation.z = 0.5;
        ellipsoid(0.04, 0.04, 0.03, mat(PAL.coral, 0.5), 0, 0, 0.075, clock);
      })();

      /* bookshelf */
      (function bookshelf() {
        var g = new THREE.Group(); g.position.set(-4.35, 0, -4.25); g.rotation.y = 0.1; room.add(g);
        var wood = mat(PAL.wood, 0.75), woodD = mat(PAL.woodDark, 0.8);
        rbox(0.12, 3.3, 0.62, wood, -0.95, 1.65, 0, g);
        rbox(0.12, 3.3, 0.62, wood, 0.95, 1.65, 0, g);
        rbox(2.02, 0.12, 0.66, wood, 0, 3.32, 0, g);
        rbox(2.02, 0.14, 0.66, woodD, 0, 0.07, 0, g);
        mesh(new THREE.BoxGeometry(1.9, 3.3, 0.05), woodD, 0, 1.65, -0.29, g);
        var shelfY = [0.14, 1.18, 2.22];
        shelfY.forEach(function (y) { rbox(1.9, 0.09, 0.6, wood, 0, y + 0.95, 0, g); });
        var bookCols = [0xf0714f, 0xf2b544, 0x17806e, 0x4a7fc9, 0x9b6bc9, 0xf6a8b8, 0x3f9e5f, 0xe4572e];
        shelfY.forEach(function (baseY, si) {
          var x = -0.82;
          while (x < 0.72) {
            if (Math.random() < 0.14) { x += 0.22; continue; }
            var bw = rand(0.09, 0.16), bh = rand(0.55, 0.82);
            var book = rbox(bw, bh, 0.42, mat(pick(bookCols), 0.8), x + bw / 2, baseY + 0.05 + bh / 2, 0.02, g);
            if (Math.random() < 0.12) book.rotation.z = 0.13;
            rbox(bw * 0.96, 0.07, 0.43, mat(0xfff6e0, 0.9), x + bw / 2, baseY + 0.05 + bh - 0.09, 0.02, g);
            x += bw + 0.015;
          }
          if (si === 1) { /* little globe on middle shelf */
            var globe = ellipsoid(0.3, 0.3, 0.3, mat(0x4a9ec9, 0.45), 0.55, baseY + 0.42, 0.02, g);
            ellipsoid(0.16, 0.11, 0.1, mat(PAL.leaf, 0.7), 0.44, baseY + 0.52, 0.24, g);
            ellipsoid(0.12, 0.09, 0.08, mat(PAL.leaf, 0.7), 0.68, baseY + 0.3, 0.25, g);
            mesh(new THREE.CylinderGeometry(0.16, 0.2, 0.07, 20), woodD, 0.55, baseY + 0.09, 0.02, g);
          }
        });
        /* plant on top */
        mesh(new THREE.CylinderGeometry(0.2, 0.15, 0.3, 18), mat(PAL.coral, 0.8), -0.55, 3.53, 0, g);
        for (var i = 0; i < 7; i++) {
          var leaf = ellipsoid(0.09, 0.3, 0.05, mat(i % 2 ? PAL.leaf : PAL.leafDark, 0.8), -0.55 + Math.cos(i * 0.9) * 0.14, 3.9, Math.sin(i * 0.9) * 0.14, g);
          leaf.rotation.set(Math.sin(i * 0.9) * 0.7, 0, Math.cos(i * 0.9) * 0.7);
        }
      })();

      /* desk + lamp */
      (function desk() {
        var g = new THREE.Group(); g.position.set(4.35, 0, -2.55); g.rotation.y = -0.32; room.add(g);
        var wood = mat(PAL.wood, 0.7);
        rbox(2.1, 0.12, 1.0, wood, 0, 1.12, 0, g);
        [[-0.92, -0.38], [0.92, -0.38], [-0.92, 0.38], [0.92, 0.38]].forEach(function (p) {
          mesh(new THREE.CylinderGeometry(0.055, 0.045, 1.1, 12), mat(PAL.woodDark, 0.75), p[0], 0.55, p[1], g);
        });
        rbox(0.7, 0.34, 0.85, mat(PAL.teal, 0.75), 0.6, 0.88, 0, g);
        ellipsoid(0.045, 0.045, 0.045, mat(PAL.mustard, 0.4), 0.6, 0.88, 0.45, g);
        /* lamp */
        mesh(new THREE.CylinderGeometry(0.2, 0.24, 0.07, 20), mat(PAL.tealDark, 0.5), -0.72, 1.22, -0.18, g);
        var stem = mesh(new THREE.CylinderGeometry(0.035, 0.035, 0.85, 10), mat(PAL.tealDark, 0.5), -0.66, 1.62, -0.18, g);
        stem.rotation.z = -0.18;
        var shade = mesh(new THREE.CylinderGeometry(0.17, 0.3, 0.42, 24, 1, true),
          new THREE.MeshStandardMaterial({ color: 0xffd166, emissive: 0xffb84d, emissiveIntensity: 0.85, roughness: 0.6, side: THREE.DoubleSide }),
          -0.55, 2.08, -0.18, g);
        shade.rotation.z = 0.35;
        var bulb = ellipsoid(0.09, 0.09, 0.09, new THREE.MeshBasicMaterial({ color: 0xfff3cf }), -0.5, 2.0, -0.18, g);
        bulb.castShadow = false;
        /* mug + pencil pot + stacked books */
        mesh(new THREE.CylinderGeometry(0.11, 0.095, 0.2, 18), mat(PAL.coral, 0.55), 0.35, 1.28, 0.22, g);
        var handle = mesh(new THREE.TorusGeometry(0.075, 0.022, 8, 20, Math.PI), mat(PAL.coral, 0.55), 0.47, 1.28, 0.22, g);
        handle.rotation.z = -Math.PI / 2;
        mesh(new THREE.CylinderGeometry(0.1, 0.09, 0.24, 16), mat(PAL.mustard, 0.6), 0.78, 1.3, -0.25, g);
        [0xf0714f, 0x17806e, 0x4a7fc9].forEach(function (c, i) {
          var pencil = mesh(new THREE.CylinderGeometry(0.018, 0.018, 0.42, 8), mat(c, 0.6), 0.74 + i * 0.045, 1.52, -0.25 + (i - 1) * 0.03, g);
          pencil.rotation.z = (i - 1) * 0.16;
        });
        rbox(0.62, 0.1, 0.45, mat(0x4a7fc9, 0.8), -0.1, 1.23, -0.15, g).rotation.y = 0.15;
        rbox(0.55, 0.09, 0.4, mat(0xf0714f, 0.8), -0.1, 1.33, -0.15, g).rotation.y = -0.08;
        /* chair */
        var chair = new THREE.Group(); chair.position.set(0.1, 0, 0.95); chair.rotation.y = Math.PI + 0.2; g.add(chair);
        rbox(0.72, 0.09, 0.68, mat(PAL.teal, 0.8), 0, 0.62, 0, chair);
        rbox(0.72, 0.85, 0.09, mat(PAL.teal, 0.8), 0, 1.12, -0.32, chair);
        [[-0.3, -0.26], [0.3, -0.26], [-0.3, 0.26], [0.3, 0.26]].forEach(function (p) {
          mesh(new THREE.CylinderGeometry(0.04, 0.035, 0.62, 10), mat(PAL.woodDark, 0.75), p[0], 0.31, p[1], chair);
        });
      })();

      /* bed */
      var BED_POS = new THREE.Vector3(-2.75, 0, 1.9);
      (function bed() {
        var g = new THREE.Group(); g.position.copy(BED_POS); g.rotation.y = 0.5; room.add(g); bedGroup = g;
        var base = mesh(new THREE.CylinderGeometry(1.25, 1.35, 0.34, 40), mat(0x9b6bc9, 0.95), 0, 0.17, 0, g);
        base.scale.set(1.15, 1, 0.92);
        var cushion = mesh(new THREE.CylinderGeometry(1.12, 1.2, 0.22, 40), mat(0xb794dd, 0.98), 0, 0.4, 0, g);
        cushion.scale.set(1.15, 1, 0.92);
        var rimB = mesh(new THREE.TorusGeometry(1.18, 0.17, 14, 44), mat(0x8a5bb5, 0.95), 0, 0.5, 0, g);
        rimB.rotation.x = Math.PI / 2; rimB.scale.set(1.15, 0.92, 1);
        var pillow = rbox(0.78, 0.22, 0.55, mat(0xfff1d6, 0.95), -0.62, 0.56, -0.15, g);
        pillow.rotation.y = 0.25;
        var blanket = ellipsoid(0.85, 0.16, 0.72, mat(0xf2b544, 0.98), 0.42, 0.52, 0.28, g);
        blanket.rotation.y = -0.3;
        ellipsoid(0.6, 0.13, 0.5, mat(0xf6c65c, 0.98), 0.55, 0.58, 0.42, g).rotation.y = -0.3;
        /* star cushion */
        var star = new THREE.Shape();
        for (var i = 0; i < 10; i++) {
          var a = -Math.PI / 2 + i * Math.PI / 5, r = i % 2 ? 0.17 : 0.36;
          var x = Math.cos(a) * r, y = Math.sin(a) * r;
          if (i === 0) star.moveTo(x, y); else star.lineTo(x, y);
        }
        star.closePath();
        var starMesh = mesh(new THREE.ExtrudeGeometry(star, { depth: 0.16, bevelEnabled: true, bevelThickness: 0.05, bevelSize: 0.05, bevelSegments: 2 }),
          mat(PAL.mustard, 0.9), -1.05, 0.62, 0.55, g);
        starMesh.rotation.set(-0.5, 0.4, 0.2);
      })();

      /* food bowl + apple */
      var BOWL_POS = new THREE.Vector3(2.6, 0, 2.2);
      var foodGroup;
      (function bowl() {
        var g = new THREE.Group(); g.position.copy(BOWL_POS); room.add(g); bowlGroup = g;
        var matDisc = mesh(new THREE.CircleGeometry(0.85, 36), mat(0xf6a8b8, 0.95), 0, 0.015, 0, g);
        matDisc.rotation.x = -Math.PI / 2; matDisc.castShadow = false;
        var pts = [];
        [[0.02, 0], [0.34, 0], [0.44, 0.06], [0.56, 0.2], [0.6, 0.34], [0.56, 0.38], [0.48, 0.3], [0.4, 0.2]].forEach(function (p) {
          pts.push(new THREE.Vector2(p[0], p[1]));
        });
        mesh(new THREE.LatheGeometry(pts, 40), mat(PAL.teal, 0.45), 0, 0, 0, g);
        var rimRing = mesh(new THREE.TorusGeometry(0.58, 0.045, 10, 40), mat(PAL.mustard, 0.5), 0, 0.36, 0, g);
        rimRing.rotation.x = Math.PI / 2;
        foodGroup = new THREE.Group(); foodGroup.position.y = 0.3; g.add(foodGroup);
        var foodCols = [0xd98a4a, 0xc9743a, 0xe8a35c, 0xb8642f];
        for (var i = 0; i < 26; i++) {
          var a = Math.random() * Math.PI * 2, rr = Math.random() * 0.36;
          ellipsoid(rand(0.07, 0.11), rand(0.06, 0.09), rand(0.07, 0.11), mat(pick(foodCols), 0.9),
            Math.cos(a) * rr, 0.05 + (0.36 - rr) * 0.22 + Math.random() * 0.04, Math.sin(a) * rr, foodGroup);
        }
        /* apple beside bowl */
        var apple = new THREE.Group(); apple.position.set(0.85, 0, 0.35); g.add(apple);
        ellipsoid(0.21, 0.2, 0.21, mat(0xe4572e, 0.35), 0, 0.19, 0, apple);
        ellipsoid(0.07, 0.1, 0.05, mat(0xffd9c9, 0.4), -0.1, 0.27, 0.14, apple).castShadow = false;
        var stemA = mesh(new THREE.CylinderGeometry(0.02, 0.028, 0.18, 8), mat(PAL.woodDark, 0.8), 0.02, 0.44, 0, apple);
        stemA.rotation.z = -0.25;
        var leafA = ellipsoid(0.13, 0.045, 0.07, mat(PAL.leaf, 0.7), 0.15, 0.47, 0, apple);
        leafA.rotation.z = -0.5;
        /* water bowl */
        var wb = new THREE.Group(); wb.position.set(-0.95, 0, 0.45); g.add(wb);
        mesh(new THREE.CylinderGeometry(0.34, 0.26, 0.2, 28), mat(0x4a7fc9, 0.5), 0, 0.1, 0, wb);
        var water = mesh(new THREE.CircleGeometry(0.3, 28),
          new THREE.MeshStandardMaterial({ color: 0x9fd8f2, roughness: 0.15, metalness: 0.1 }), 0, 0.19, 0, wb);
        water.rotation.x = -Math.PI / 2; water.castShadow = false;
      })();

      /* big study book on the rug */
      var BOOK_POS = new THREE.Vector3(1.62, 0, 0.32);
      var pageR;
      (function studyBook() {
        var g = new THREE.Group(); g.position.copy(BOOK_POS); g.rotation.y = -0.12; room.add(g); bookGroup = g;
        var pageTex = canvasTex(256, 320, function (ctx, w, h) {
          ctx.fillStyle = '#fffaf0'; ctx.fillRect(0, 0, w, h);
          ctx.fillStyle = '#f0714f'; ctx.beginPath(); ctx.arc(w * 0.5, 74, 34, 0, 7); ctx.fill();
          ctx.fillStyle = '#ffd166'; ctx.beginPath(); ctx.arc(w * 0.5, 74, 22, 0, 7); ctx.fill();
          ctx.fillStyle = 'rgba(51,65,60,.55)';
          for (var i = 0; i < 7; i++) ctx.fillRect(34, 140 + i * 24, w - 68 - (i % 3) * 26, 8);
        });
        var pageMat = new THREE.MeshStandardMaterial({ map: pageTex, roughness: 0.9 });
        [-1, 1].forEach(function (side) {
          var cover = rbox(0.72, 0.06, 0.95, mat(0x9b3d54, 0.75), side * 0.35, 0.1, 0, g);
          cover.rotation.z = side * -0.13;
          var page = rbox(0.66, 0.035, 0.88, pageMat, side * 0.34, 0.16, 0, g);
          page.rotation.z = side * -0.13;
          if (side === 1) pageR = page;
        });
        rbox(0.1, 0.09, 0.95, mat(0x7c2f42, 0.8), 0, 0.07, 0, g);
        /* bookmark ribbon */
        var ribbon = rbox(0.09, 0.02, 0.5, mat(PAL.mustard, 0.8), 0.12, 0.2, 0.42, g);
        ribbon.rotation.y = 0.3;
        /* cushion to sit on */
        var sit = mesh(new THREE.CylinderGeometry(0.62, 0.7, 0.18, 32), mat(PAL.coral, 0.95), 0, 0.09, -0.95, g);
        sit.scale.set(1, 1, 0.9);
      })();

      /* toys: ball + letter blocks + plant */
      (function toys() {
        var ball = new THREE.Group(); ball.position.set(-2.35, 0.34, 3.15); room.add(ball);
        ellipsoid(0.34, 0.34, 0.34, mat(0xf2b544, 0.5), 0, 0, 0, ball);
        var stripe = mesh(new THREE.TorusGeometry(0.335, 0.07, 10, 36), mat(PAL.teal, 0.5), 0, 0, 0, ball);
        stripe.rotation.x = Math.PI / 2.4;
        var stripe2 = mesh(new THREE.TorusGeometry(0.335, 0.05, 10, 36), mat(PAL.coral, 0.5), 0, 0, 0, ball);
        stripe2.rotation.set(0.4, 0.8, 0);

        var letters = ['A', 'B', 'C'];
        var blockCols = [0xf0714f, 0x17806e, 0x4a7fc9];
        letters.forEach(function (L, i) {
          var tex = canvasTex(128, 128, function (g, w, h) {
            g.fillStyle = '#fff6e0'; g.fillRect(0, 0, w, h);
            g.strokeStyle = 'rgba(0,0,0,.18)'; g.lineWidth = 8; g.strokeRect(8, 8, w - 16, h - 16);
            g.fillStyle = '#33413c'; g.font = '900 72px Nunito, sans-serif';
            g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillText(L, w / 2, h / 2 + 4);
          });
          var b = rbox(0.46, 0.46, 0.46, new THREE.MeshStandardMaterial({ map: tex, roughness: 0.8 }),
            -1.7 + i * 0.5, 0.23 + (i === 1 ? 0.46 : 0), -3.1 + (i % 2) * 0.22, room);
          b.rotation.y = rand(-0.4, 0.4);
          b.material.color.set(blockCols[i]).lerp(new THREE.Color(0xffffff), 0.55);
        });

        var plant = new THREE.Group(); plant.position.set(5.35, 0, 0.6); room.add(plant);
        mesh(new THREE.CylinderGeometry(0.42, 0.32, 0.62, 20), mat(PAL.coral, 0.85), 0, 0.31, 0, plant);
        mesh(new THREE.CylinderGeometry(0.45, 0.45, 0.1, 20), mat(0xd95f3e, 0.85), 0, 0.64, 0, plant);
        for (var i = 0; i < 9; i++) {
          var a = i / 9 * Math.PI * 2;
          var lf = ellipsoid(0.13, 0.62, 0.06, mat(i % 2 ? PAL.leaf : PAL.leafDark, 0.85),
            Math.cos(a) * 0.24, 1.15, Math.sin(a) * 0.24, plant);
          lf.rotation.set(Math.sin(a) * 0.55, 0, -Math.cos(a) * 0.55);
        }
      })();

      /* floating dust motes */
      var dust;
      (function makeDust() {
        var N = 130, pos = new Float32Array(N * 3);
        for (var i = 0; i < N; i++) {
          pos[i * 3] = rand(-5.5, 5.5); pos[i * 3 + 1] = rand(0.4, 5.2); pos[i * 3 + 2] = rand(-4.2, 4.2);
        }
        var geo = new THREE.BufferGeometry();
        geo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
        var tex = canvasTex(64, 64, function (g) {
          var grad = g.createRadialGradient(32, 32, 2, 32, 32, 30);
          grad.addColorStop(0, 'rgba(255,244,214,1)'); grad.addColorStop(1, 'rgba(255,244,214,0)');
          g.fillStyle = grad; g.fillRect(0, 0, 64, 64);
        });
        dust = new THREE.Points(geo, new THREE.PointsMaterial({
          size: 0.09, map: tex, transparent: true, opacity: 0.55, depthWrite: false, color: 0xfff0c8
        }));
        scene.add(dust);
      })();

      /* floor tap marker */
      var marker = mesh(new THREE.TorusGeometry(0.32, 0.035, 8, 36),
        new THREE.MeshBasicMaterial({ color: 0xffd166, transparent: true, opacity: 0 }), 0, 0.04, 0, scene);
      marker.rotation.x = Math.PI / 2; marker.castShadow = false; marker.receiveShadow = false;
      var markerT = 99;

      var groundCatcher = null, BOUND = { x: 4.7, zMin: -3.6, zMax: 4.4 };
      if (SOLO) {
        room.visible = false; dust.visible = false; marker.visible = false;
        groundCatcher = new THREE.Mesh(new THREE.PlaneGeometry(120, 40), new THREE.ShadowMaterial({ opacity: 0.17 }));
        groundCatcher.rotation.x = -Math.PI / 2; groundCatcher.position.y = 0.002; groundCatcher.receiveShadow = true;
        scene.add(groundCatcher);
        scene.add(sun.target);
        BOUND = { x: 3, zMin: -0.4, zMax: 0.6 };
      }
      var layGrass = null, grassNight = null;
      if (SOLO && !STILL && Q.get('ground') === 'grass') (function () {
        var cv = document.createElement('canvas'); cv.width = 512; cv.height = 64;
        var g = cv.getContext('2d');
        var lg = g.createLinearGradient(0, 0, 0, 64); lg.addColorStop(0, '#7fbf5a'); lg.addColorStop(1, '#5c9e43');
        g.fillStyle = lg; g.fillRect(0, 0, 512, 64);
        for (var i = 0; i < 900; i++) {                               /* speckles so it reads as turf */
          g.fillStyle = Math.random() < 0.5 ? 'rgba(40,90,30,.25)' : 'rgba(190,230,140,.25)';
          g.fillRect(Math.random() * 512, Math.random() * 64, 2, 1.5);
        }
        var fade = g.createLinearGradient(0, 0, 512, 0);             /* soft ends: no hard box edge */
        fade.addColorStop(0, 'rgba(0,0,0,1)'); fade.addColorStop(0.07, 'rgba(0,0,0,0)');
        fade.addColorStop(0.93, 'rgba(0,0,0,0)'); fade.addColorStop(1, 'rgba(0,0,0,1)');
        g.globalCompositeOperation = 'destination-out'; g.fillStyle = fade; g.fillRect(0, 0, 512, 64);
        var back = g.createLinearGradient(0, 0, 0, 64); back.addColorStop(0, 'rgba(0,0,0,.85)'); back.addColorStop(0.35, 'rgba(0,0,0,0)'); back.addColorStop(0.8, 'rgba(0,0,0,0)'); back.addColorStop(1, 'rgba(0,0,0,.9)');
        g.fillStyle = back; g.fillRect(0, 0, 512, 64);
        var tex = new THREE.CanvasTexture(cv); tex.colorSpace = THREE.SRGBColorSpace;
        var turf = new THREE.Mesh(new THREE.PlaneGeometry(1, 1.5),
          new THREE.MeshStandardMaterial({ map: tex, transparent: true, roughness: 1, depthWrite: false }));
        turf.rotation.x = -Math.PI / 2; turf.position.set(0, 0.001, 0.2); turf.receiveShadow = true; scene.add(turf);
        var N = 700, blade = new THREE.ConeGeometry(0.028, 1, 3); blade.translate(0, 0.5, 0);
        var blades = new THREE.InstancedMesh(blade, new THREE.MeshStandardMaterial({ roughness: 0.9 }), N);
        blades.castShadow = false; blades.receiveShadow = true; scene.add(blades);
        var seeds = [], m4 = new THREE.Matrix4(), q = new THREE.Quaternion(), e = new THREE.Euler(), col = new THREE.Color();
        for (var j = 0; j < N; j++) {
          seeds.push([Math.random(), Math.random(), rand(0.08, 0.2), rand(-0.35, 0.35), rand(-0.3, 0.3)]);
          blades.setColorAt(j, col.setHSL(rand(0.25, 0.31), rand(0.45, 0.6), rand(0.36, 0.5)));
        }
        groundCatcher.material.opacity = 0; groundCatcher.material.depthWrite = false; groundCatcher.material.colorWrite = false;   /* the turf takes the shadow now; the catcher only takes floor taps */
        grassNight = function (n) { var k = 1 - n * 0.64; turf.material.color.setRGB(k * 0.92, k, k * 1.05); blades.material.color.setRGB(k * 0.9, k, k * 1.08); };
        layGrass = function (half) {
          var wd = half * 2 + 0.4; turf.scale.x = wd;
          for (var j = 0; j < N; j++) {
            var sd = seeds[j], x = (sd[0] - 0.5) * wd * 0.9, edge = 1 - Math.pow(Math.abs(sd[0] - 0.5) * 2, 6);
            var z = -0.45 + sd[1] * 1.35;
            e.set(sd[4], 0, sd[3]); q.setFromEuler(e);
            m4.compose(new THREE.Vector3(x, 0, z), q, new THREE.Vector3(1, sd[2] * edge, 1));
            blades.setMatrixAt(j, m4);
          }
          blades.instanceMatrix.needsUpdate = true;
        };
      })();
      function hideProps() { if (SOLO) [bowlGroup, bookGroup, bedGroup].forEach(function (g) { g.visible = false; }); }
      function placeProp(g, pos, dx, z) {
        var x = petRoot.position.x + dx;
        if (Math.abs(x) > BOUND.x) x = petRoot.position.x - dx;
        pos.set(x, 0, z); g.position.copy(pos); g.visible = true;
      }

      /* ================= MOMO ================= */
      var furMat = mat(0xf0a35e, 0.85);
      var furDarkMat = mat(0xd9823f, 0.85);
      var creamMat = mat(0xfff1d6, 0.9);
      var pinkMat = mat(0xf6a8b8, 0.8);
      var noseMat = mat(0xd95f7e, 0.45);
      var mouthMat = mat(0x7a3b2e, 0.6);
      var eyeMat = new THREE.MeshStandardMaterial({ color: 0x2b1c12, roughness: 0.18, emissive: 0x000000, emissiveIntensity: 0 });
      var scarfMat = mat(PAL.teal, 0.9);
      var backpackMat = mat(PAL.teal, 0.8);
      var cheekMat = new THREE.MeshStandardMaterial({ color: 0xf28ba0, roughness: 0.9, transparent: true, opacity: 0.75 });
      cheekMat.envMapIntensity = 0.2;
      var currentFurColor = new THREE.Color(0xf0a35e);
      var FUR_SICK = new THREE.Color(0xb9c48a);
      var currentPet = 'cat';
      var backpackGroup = null, scarfGroup = null, muzzleMesh = null, noseMesh = null, bellyMesh = null;

      var petRoot = new THREE.Group(); petRoot.position.set(0, 0, SOLO ? 0 : 0.85); scene.add(petRoot);
      if (SOLO) { [bowlGroup, bookGroup, bedGroup].forEach(function (g) { scene.add(g); }); hideProps(); }
      var petBody = new THREE.Group(); petRoot.add(petBody);

      /* tail (behind body) */
      var tail = new THREE.Group(); tail.position.set(0, 0.42, -0.48); petBody.add(tail);
      (function buildTail() {
        var pts = [[0, 0, -0.1, 0.17], [0.05, 0.16, -0.34, 0.21], [0.1, 0.42, -0.46, 0.23], [0.08, 0.7, -0.44, 0.2], [0.02, 0.94, -0.32, 0.16]];
        pts.forEach(function (p, i) {
          var seg = ellipsoid(p[3], p[3] * 1.15, p[3], i === pts.length - 1 ? creamMat : (i % 2 ? furDarkMat : furMat), p[0], p[1], p[2], tail);
          seg.userData.pet = 'cat';
        });
      })();

      /* backpack */
      (function backpack() {
        var bp = new THREE.Group(); bp.position.set(0, 0.78, -0.52); bp.rotation.x = 0.12; petBody.add(bp);
        backpackGroup = bp;
        rbox(0.62, 0.78, 0.34, backpackMat, 0, 0, 0, bp);
        rbox(0.64, 0.3, 0.36, mat(PAL.tealDark, 0.8), 0, 0.26, 0, bp);
        rbox(0.4, 0.34, 0.1, mat(PAL.mustard, 0.8), 0, -0.12, -0.2, bp);
        ellipsoid(0.06, 0.06, 0.04, mat(0xfff1d6, 0.6), 0, 0.1, -0.2, bp);
      })();

      /* body: lathe pear shape */
      (function buildBody() {
        var profile = [[0.01, 0], [0.4, 0.01], [0.57, 0.16], [0.62, 0.45], [0.56, 0.8], [0.42, 1.06], [0.2, 1.2], [0.01, 1.25]]
          .map(function (p) { return new THREE.Vector2(p[0], p[1]); });
        mesh(new THREE.LatheGeometry(profile, 44), furMat, 0, 0.16, 0, petBody);
        bellyMesh = ellipsoid(0.36, 0.46, 0.22, creamMat, 0, 0.62, 0.38, petBody); /* belly */
      })();

      /* scarf */
      (function scarf() {
        scarfGroup = new THREE.Group(); petBody.add(scarfGroup);
        var ring = mesh(new THREE.TorusGeometry(0.4, 0.13, 14, 36), scarfMat, 0, 1.24, 0.02, scarfGroup);
        ring.rotation.x = Math.PI / 2 - 0.18; ring.scale.set(1, 1, 1.15);
        var tailS = rbox(0.22, 0.5, 0.09, scarfMat, 0.37, 0.94, 0.42, scarfGroup);
        tailS.rotation.set(0.1, -0.15, 0.14);
        rbox(0.23, 0.09, 0.1, mat(PAL.mustard, 0.9), 0.41, 0.76, 0.45, scarfGroup).rotation.z = 0.14;
        rbox(0.23, 0.09, 0.1, mat(0xfff1d6, 0.9), 0.39, 0.88, 0.44, scarfGroup).rotation.z = 0.14;
      })();

      /* arms */
      function buildArm(side) {
        var pivot = new THREE.Group(); pivot.position.set(side * 0.52, 0.98, 0.05); petBody.add(pivot);
        var arm = capsule(0.14, 0.3, furMat, 0, -0.24, 0, pivot);
        arm.scale.set(1, 1, 0.9);
        var paw = ellipsoid(0.15, 0.13, 0.15, creamMat, 0, -0.5, 0.02, pivot); /* paw */
        var beans = [-0.06, 0, 0.06].map(function (dx) {
          var b = ellipsoid(0.035, 0.05, 0.035, pinkMat, dx, -0.55, 0.13, pivot);
          b.castShadow = false;
          return b;
        });
        pivot.userData.armMesh = arm;
        pivot.userData.pawMesh = paw;
        pivot.userData.beans = beans;
        pivot.userData.side = side;
        return pivot;
      }
      var armL = buildArm(-1), armR = buildArm(1);

      /* feet */
      function buildFoot(side) {
        var pivot = new THREE.Group(); pivot.position.set(side * 0.27, 0.24, 0.05); petBody.add(pivot);
        var leg = capsule(0.13, 0.12, furMat, 0, -0.08, 0, pivot);
        var footMesh = ellipsoid(0.17, 0.11, 0.29, creamMat, 0, -0.16, 0.12, pivot);
        var toes = [-0.07, 0.07].map(function (dx) {
          var t = ellipsoid(0.045, 0.04, 0.06, pinkMat, dx, -0.13, 0.38, pivot);
          t.castShadow = false;
          return t;
        });
        pivot.userData.legMesh = leg;
        pivot.userData.footMesh = footMesh;
        pivot.userData.toes = toes;
        pivot.userData.side = side;
        return pivot;
      }
      var footL = buildFoot(-1), footR = buildFoot(1);

      /* head */
      var head = new THREE.Group(); head.position.set(0, 1.52, 0.02); petBody.add(head);
      var eyeL, eyeR, browL, browR, cheekL, cheekR, earL, earR, icePack;
      var mouths = {};
      var happyEyeL, happyEyeR;
      (function buildHead() {
        var skull = ellipsoid(0.63, 0.58, 0.59, furMat, 0, 0, 0, head);
        muzzleMesh = ellipsoid(0.4, 0.3, 0.24, creamMat, 0, -0.2, 0.4, head); /* muzzle */

        /* ears */
        function buildEar(side) {
          var pivot = new THREE.Group(); pivot.position.set(side * 0.37, 0.44, -0.02); head.add(pivot);
          var ear = mesh(new THREE.ConeGeometry(0.26, 0.62, 24), furMat, 0, 0.26, 0, pivot);
          ear.scale.set(1, 1, 0.58); ear.userData.pet = 'cat';
          var inner = mesh(new THREE.ConeGeometry(0.16, 0.42, 20), pinkMat, 0, 0.2, 0.09, pivot);
          inner.scale.set(1, 1, 0.4); inner.userData.pet = 'cat';
          ellipsoid(0.09, 0.09, 0.07, furDarkMat, 0, 0.58, 0, pivot).userData.pet = 'cat';
          pivot.userData.side = side;
          pivot.rotation.z = side * -0.16;
          return pivot;
        }
        earL = buildEar(-1); earR = buildEar(1);

        /* hair tuft */
        [-0.14, 0, 0.14].forEach(function (dx, i) {
          var tuft = mesh(new THREE.ConeGeometry(0.09, 0.34, 12), furDarkMat, dx, 0.62, 0.08, head);
          tuft.rotation.z = dx * -2.2; tuft.rotation.x = -0.25;
          tuft.userData.pet = 'cat';
        });

        /* eyes */
        function buildEye(side) {
          var g = new THREE.Group(); g.position.set(side * 0.24, 0.1, 0.52); head.add(g);
          var ball = ellipsoid(0.095, 0.115, 0.06, eyeMat, 0, 0, 0, g);
          ball.castShadow = false;
          var iris = ellipsoid(0.045, 0.055, 0.02, mat(0x6b3f1d, 0.25), 0, -0.01, 0.045, g);
          iris.castShadow = false;
          g.userData.iris = iris;
          ellipsoid(0.032, 0.032, 0.02, new THREE.MeshBasicMaterial({ color: 0xffffff }), 0.035, 0.045, 0.055, g).castShadow = false;
          ellipsoid(0.016, 0.016, 0.015, new THREE.MeshBasicMaterial({ color: 0xffffff }), -0.03, -0.04, 0.055, g).castShadow = false;
          return g;
        }
        eyeL = buildEye(-1); eyeR = buildEye(1);

        /* happy closed-eye arcs */
        function happyEye(side) {
          var arc = mesh(new THREE.TorusGeometry(0.1, 0.022, 8, 24, Math.PI), mouthMat, side * 0.24, 0.08, 0.55, head);
          arc.castShadow = false; arc.visible = false;
          return arc;
        }
        happyEyeL = happyEye(-1); happyEyeR = happyEye(1);

        /* brows */
        function brow(side) {
          var b = capsule(0.02, 0.1, furDarkMat, side * 0.24, 0.32, 0.54, head);
          b.rotation.z = Math.PI / 2 + side * 0.12; b.castShadow = false;
          return b;
        }
        browL = brow(-1); browR = brow(1);

        /* nose + cheeks */
        noseMesh = ellipsoid(0.075, 0.05, 0.045, noseMat, 0, -0.08, 0.62, head);
        noseMesh.castShadow = false;
        cheekL = ellipsoid(0.14, 0.085, 0.045, cheekMat, -0.4, -0.14, 0.46, head);
        cheekR = ellipsoid(0.14, 0.085, 0.045, cheekMat, 0.4, -0.14, 0.46, head);
        cheekL.castShadow = cheekR.castShadow = false;

        /* mouths */
        var smile = mesh(new THREE.TorusGeometry(0.11, 0.021, 8, 28, Math.PI), mouthMat, 0, -0.2, 0.6, head);
        smile.rotation.z = Math.PI; smile.castShadow = false;
        mouths.smile = smile;
        var grin = new THREE.Group(); grin.position.set(0, -0.24, 0.58); head.add(grin);
        ellipsoid(0.11, 0.13, 0.05, mat(0x6e2f28, 0.6), 0, 0, 0, grin).castShadow = false;
        ellipsoid(0.075, 0.05, 0.04, mat(0xf28ba0, 0.6), 0, -0.06, 0.03, grin).castShadow = false;
        rbox(0.09, 0.05, 0.03, mat(0xffffff, 0.4), 0, 0.09, 0.04, grin).castShadow = false;
        grin.visible = false; mouths.grin = grin;
        var frown = mesh(new THREE.TorusGeometry(0.09, 0.021, 8, 28, Math.PI), mouthMat, 0, -0.3, 0.6, head);
        frown.castShadow = false; frown.visible = false; mouths.frown = frown;
        var oMouth = mesh(new THREE.TorusGeometry(0.05, 0.02, 8, 24), mouthMat, 0, -0.24, 0.61, head);
        oMouth.castShadow = false; oMouth.visible = false; mouths.o = oMouth;
        var wobble = mesh(new THREE.TorusGeometry(0.09, 0.02, 8, 28, Math.PI * 1.2), mouthMat, 0, -0.22, 0.6, head);
        wobble.rotation.z = Math.PI * 0.9; wobble.castShadow = false; wobble.visible = false; mouths.wobble = wobble;

        /* ice pack for sick state */
        icePack = new THREE.Group(); icePack.position.set(0.08, 0.58, 0.1); icePack.rotation.set(-0.25, 0, 0.3); head.add(icePack);
        rbox(0.52, 0.18, 0.44, mat(0xa8d8ea, 0.35), 0, 0, 0, icePack);
        rbox(0.3, 0.05, 0.1, mat(0xffffff, 0.5), 0, 0.1, 0, icePack);
        rbox(0.1, 0.05, 0.3, mat(0xffffff, 0.5), 0, 0.1, 0, icePack);
        icePack.visible = false;
      })();

      /* ================= pet variants (cat / puppy / owl / panda / bunny / robot) ================= */
      var owlBeakLower = null, bunnyTeeth = null, robotAntennaMat = null;
      var earDroopScale = 1;
      (function buildVariants() {
        function tag(obj, pet) { obj.userData.pet = pet; return obj; }
        var orangeMat = mat(0xf2a541, 0.6);
        var robotTealMat = mat(0x17806e, 0.4);
        var glowCyanMat = new THREE.MeshStandardMaterial({ color: 0x7fe0cf, emissive: 0x2fd8bd, emissiveIntensity: 1.6, roughness: 0.4 });
        var whiteMat = mat(0xffffff, 0.5);

        /* ears per pet (inside the animated ear pivots) */
        [earL, earR].forEach(function (pivot) {
          var side = pivot.userData.side;
          /* puppy: long floppy ears */
          var flop = capsule(0.17, 0.38, furDarkMat, side * 0.12, -0.24, 0, pivot);
          flop.scale.set(1, 1, 0.55); flop.rotation.z = side * 0.38; tag(flop, 'puppy');
          var flopIn = capsule(0.1, 0.26, pinkMat, side * 0.16, -0.26, 0.08, pivot);
          flopIn.scale.set(1, 1, 0.4); flopIn.rotation.z = side * 0.38; tag(flopIn, 'puppy');
          /* owl: little feather tufts */
          var tuft = mesh(new THREE.ConeGeometry(0.15, 0.42, 16), furDarkMat, side * 0.06, 0.2, 0, pivot);
          tuft.scale.set(1, 1, 0.55); tuft.rotation.z = side * -0.4; tag(tuft, 'owl');
          /* panda: round black ears */
          tag(ellipsoid(0.23, 0.23, 0.13, furDarkMat, side * 0.07, 0.16, -0.02, pivot), 'panda');
          tag(ellipsoid(0.12, 0.12, 0.06, pinkMat, side * 0.07, 0.16, 0.09, pivot), 'panda');
          /* bunny: long upright ears */
          var longEar = capsule(0.14, 0.54, furMat, side * 0.04, 0.46, 0, pivot);
          longEar.scale.set(1, 1, 0.6); longEar.rotation.z = side * -0.1; tag(longEar, 'bunny');
          var longIn = capsule(0.08, 0.38, pinkMat, side * 0.04, 0.44, 0.08, pivot);
          longIn.scale.set(1, 1, 0.4); longIn.rotation.z = side * -0.1; tag(longIn, 'bunny');
          /* robot: headphone ear caps */
          var cap = mesh(new THREE.CylinderGeometry(0.19, 0.19, 0.14, 24), robotTealMat, side * 0.27, -0.34, 0, pivot);
          cap.rotation.z = Math.PI / 2; tag(cap, 'robot');
          tag(ellipsoid(0.05, 0.1, 0.1, glowCyanMat, side * 0.35, -0.34, 0, pivot), 'robot');
        });

        /* tails per pet */
        (function tails() {
          [[0, 0.02, -0.16, 0.11], [0.06, 0.22, -0.3, 0.1], [0.1, 0.44, -0.34, 0.1]].forEach(function (p, i) {
            tag(ellipsoid(p[3], p[3] * 1.3, p[3], i === 2 ? creamMat : furDarkMat, p[0], p[1], p[2], tail), 'puppy');
          });
          [-0.4, 0, 0.4].forEach(function (ry) {
            var feather = rbox(0.2, 0.5, 0.06, furDarkMat, Math.sin(ry) * 0.22, 0.08, -0.24, tail);
            feather.rotation.set(0.7, ry, ry * 0.5); tag(feather, 'owl');
          });
          tag(ellipsoid(0.21, 0.21, 0.21, furMat, 0, 0.14, -0.2, tail), 'panda');
          tag(ellipsoid(0.26, 0.26, 0.26, creamMat, 0, 0.2, -0.22, tail), 'bunny');
          tag(ellipsoid(0.17, 0.17, 0.17, creamMat, 0.12, 0.36, -0.24, tail), 'bunny');
          var hover = mesh(new THREE.TorusGeometry(0.3, 0.05, 10, 32), glowCyanMat, 0, 0.3, -0.2, tail);
          hover.rotation.x = Math.PI / 2.3; tag(hover, 'robot');
        })();

        /* arms: owl wings, robot cuffs */
        [armL, armR].forEach(function (pivot) {
          var side = pivot.userData.side;
          var wing = ellipsoid(0.17, 0.44, 0.08, furDarkMat, side * 0.12, -0.34, -0.03, pivot);
          wing.rotation.z = side * 0.28; tag(wing, 'owl');
          var wingTip = ellipsoid(0.12, 0.3, 0.06, furMat, side * 0.2, -0.52, -0.02, pivot);
          wingTip.rotation.z = side * 0.4; tag(wingTip, 'owl');
          var cuff = mesh(new THREE.TorusGeometry(0.16, 0.05, 10, 24), robotTealMat, 0, -0.42, 0, pivot);
          cuff.rotation.x = Math.PI / 2; tag(cuff, 'robot');
        });

        /* feet: owl toes */
        [footL, footR].forEach(function (pivot) {
          [-0.11, 0, 0.11].forEach(function (dx) {
            var toe = mesh(new THREE.ConeGeometry(0.055, 0.24, 12), orangeMat, dx, -0.2, 0.24, pivot);
            toe.rotation.x = Math.PI / 2 + 0.35; tag(toe, 'owl');
          });
        });

        /* head + body extras per pet */
        (function extras() {
          /* cat whiskers + forehead stripes */
          [-1, 1].forEach(function (side) {
            for (var i = 0; i < 3; i++) {
              var w = mesh(new THREE.CylinderGeometry(0.009, 0.009, 0.44, 6), whiteMat,
                side * 0.52, -0.12 - i * 0.08, 0.5, head);
              w.rotation.z = side * (1.42 - i * 0.16); w.castShadow = false; tag(w, 'cat');
            }
          });
          [-0.16, 0, 0.16].forEach(function (dx) {
            var stripe = rbox(0.07, 0.17, 0.04, furDarkMat, dx, 0.48, 0.44, head);
            stripe.rotation.x = -0.55; stripe.castShadow = false; tag(stripe, 'cat');
          });
          /* puppy eye spot + collar tag */
          var spot = ellipsoid(0.21, 0.25, 0.07, furDarkMat, -0.27, 0.15, 0.44, head);
          spot.rotation.z = 0.3; tag(spot, 'puppy');
          tag(ellipsoid(0.09, 0.11, 0.04, mat(0xf2b544, 0.35), 0, 1.02, 0.56, petBody), 'puppy');
          /* owl face discs + beak + belly scallops */
          [-1, 1].forEach(function (side) {
            tag(ellipsoid(0.22, 0.25, 0.07, creamMat, side * 0.24, 0.1, 0.45, head), 'owl');
          });
          var beakUp = mesh(new THREE.ConeGeometry(0.14, 0.26, 18), orangeMat, 0, -0.13, 0.57, head);
          beakUp.rotation.x = Math.PI - 0.35; beakUp.scale.set(1.15, 1, 0.8); tag(beakUp, 'owl');
          owlBeakLower = mesh(new THREE.ConeGeometry(0.1, 0.18, 16), mat(0xd98a2e, 0.6), 0, -0.27, 0.54, head);
          owlBeakLower.rotation.x = Math.PI - 0.2; tag(owlBeakLower, 'owl');
          [[0, 0.88], [-0.16, 0.68], [0.16, 0.68], [0, 0.5], [-0.15, 0.34], [0.15, 0.34]].forEach(function (p) {
            var sc = ellipsoid(0.1, 0.07, 0.04, furDarkMat, p[0], p[1], 0.55, petBody);
            sc.castShadow = false; tag(sc, 'owl');
          });
          /* panda eye patches */
          [-1, 1].forEach(function (side) {
            var patch = ellipsoid(0.16, 0.22, 0.06, furDarkMat, side * 0.25, 0.1, 0.47, head);
            patch.rotation.z = side * -0.35; tag(patch, 'panda');
          });
          /* bunny buck teeth */
          bunnyTeeth = rbox(0.14, 0.17, 0.045, whiteMat, 0, -0.36, 0.57, head);
          tag(bunnyTeeth, 'bunny');
          /* robot face screen, antenna, chest panel */
          var screen = rbox(0.96, 0.76, 0.2, new THREE.MeshStandardMaterial({
            color: 0x14333a, roughness: 0.25, metalness: 0.3, emissive: 0x0a2e33, emissiveIntensity: 0.7
          }), 0, 0.02, 0.37, head);
          tag(screen, 'robot');
          var stem = mesh(new THREE.CylinderGeometry(0.03, 0.03, 0.34, 10), robotTealMat, 0, 0.68, 0, head);
          tag(stem, 'robot');
          robotAntennaMat = new THREE.MeshStandardMaterial({ color: 0xffd166, emissive: 0xffb84d, emissiveIntensity: 1.4, roughness: 0.4 });
          tag(ellipsoid(0.11, 0.11, 0.11, robotAntennaMat, 0, 0.9, 0, head), 'robot');
          tag(rbox(0.54, 0.44, 0.1, whiteMat, 0, 0.74, 0.5, petBody), 'robot');
          tag(ellipsoid(0.1, 0.1, 0.05, new THREE.MeshStandardMaterial({ color: 0xf2607e, emissive: 0xd63d5f, emissiveIntensity: 0.9, roughness: 0.4 }), 0, 0.82, 0.57, petBody), 'robot');
          tag(ellipsoid(0.05, 0.05, 0.04, glowCyanMat, -0.14, 0.62, 0.57, petBody), 'robot');
          tag(ellipsoid(0.05, 0.05, 0.04, mat(0xf2b544, 0.4), 0.14, 0.62, 0.57, petBody), 'robot');
        })();
      })();

      var PETS = {
        cat:    { name: 'Momo',   label: 'Cat',    role: 'Cat · Encourager',      fur: 0xf0a35e, dark: 0xd9823f, cream: 0xfff1d6, nose: 0xd95f7e, mouth: 0x7a3b2e, scarf: 0x17806e, backpack: 0x17806e, earDroop: 1,    headScale: 1,    bodyScaleY: 1 },
        puppy:  { name: 'Biscuit', label: 'Puppy', role: 'Puppy · Revision buddy', fur: 0xe8c39a, dark: 0x9a6a42, cream: 0xfff6e8, nose: 0x333333, mouth: 0x7a3b2e, scarf: 0xf0714f, backpack: 0xf0714f, earDroop: 0.35, headScale: 1.02, bodyScaleY: 0.98, noseScale: 1.7 },
        owl:    { name: 'Hoot',   label: 'Owl',    role: 'Owl · Hint giver',      fur: 0x3e7cb1, dark: 0x2c5a84, cream: 0xfdf3d8, nose: 0xf2a541, mouth: 0x7a3b2e, scarf: 0xf2b544, backpack: 0xf2b544, earDroop: 0.7,  headScale: 1.07, bodyScaleY: 0.92, hideMuzzle: true, hideNose: true, wings: true },
        panda:  { name: 'Bao',    label: 'Panda',  role: 'Panda · Calm coach',    fur: 0xf7f3ea, dark: 0x2e2e33, cream: 0xffffff, nose: 0x2e2e33, mouth: 0x555555, scarf: 0xf0714f, backpack: 0x2e9e6b, earDroop: 0.45, headScale: 1.05, bodyScaleY: 0.96, darkLimbs: true, noseScale: 1.25 },
        bunny:  { name: 'Clover', label: 'Bunny',  role: 'Bunny · Challenger',    fur: 0xd9c8e8, dark: 0xb8a6d9, cream: 0xffffff, nose: 0xf28ba0, mouth: 0x9b5b7a, scarf: 0xf6a8b8, backpack: 0x9b6bc9, earDroop: 1.25, headScale: 0.99, bodyScaleY: 0.97, footScaleZ: 1.35 },
        robot:  { name: 'Muse',   label: 'Robot',  role: 'Muse robot · Explainer', fur: 0xdfe8ec, dark: 0x9fb6bd, cream: 0xffffff, nose: 0x17806e, mouth: 0x7fe0cf, scarf: 0x17806e, backpack: 0x17806e, earDroop: 0.15, headScale: 1.03, bodyScaleY: 0.98, hideMuzzle: true, hideNose: true, hideScarf: true, hideBackpack: true, hideBrows: true, metal: true, glowFace: true }
      };
      function petCfg() { return PETS[currentPet]; }

      function applyPetVisual(key) {
        currentPet = PETS[key] ? key : 'cat';
        var cfg = petCfg();
        currentFurColor.set(cfg.fur);
        furMat.color.set(cfg.fur);
        furMat.metalness = cfg.metal ? 0.45 : 0;
        furMat.roughness = cfg.metal ? 0.35 : 0.85;
        furDarkMat.color.set(cfg.dark);
        creamMat.color.set(cfg.cream);
        noseMat.color.set(cfg.nose);
        mouthMat.color.set(cfg.mouth);
        mouthMat.emissive.set(cfg.glowFace ? 0x1d9e8a : 0x000000);
        mouthMat.emissiveIntensity = cfg.glowFace ? 1.2 : 0;
        eyeMat.color.set(cfg.glowFace ? 0x7fe0cf : 0x2b1c12);
        eyeMat.emissive.set(cfg.glowFace ? 0x2fd8bd : 0x000000);
        eyeMat.emissiveIntensity = cfg.glowFace ? 1.8 : 0;
        scarfMat.color.set(cfg.scarf);
        backpackMat.color.set(cfg.backpack);
        earDroopScale = cfg.earDroop;
        head.scale.setScalar(cfg.headScale);
        petBody.scale.y = cfg.bodyScaleY; /* animate() re-applies squash on top via userData */
        petBody.userData.baseScaleY = cfg.bodyScaleY;
        muzzleMesh.visible = !cfg.hideMuzzle;
        noseMesh.visible = !cfg.hideNose;
        noseMesh.scale.set(0.075 * (cfg.noseScale || 1), 0.05 * (cfg.noseScale || 1), 0.045);
        scarfGroup.visible = !cfg.hideScarf;
        backpackGroup.visible = !cfg.hideBackpack;
        browL.visible = browR.visible = !cfg.hideBrows;
        cheekL.visible = cheekR.visible = currentPet !== 'owl';
        if (eyeL.userData.iris) eyeL.userData.iris.visible = !cfg.glowFace;
        if (eyeR.userData.iris) eyeR.userData.iris.visible = !cfg.glowFace;
        bellyMesh.visible = currentPet !== 'robot';
        [armL, armR].forEach(function (pivot) {
          pivot.userData.armMesh.visible = !cfg.wings;
          pivot.userData.pawMesh.visible = !cfg.wings;
          pivot.userData.beans.forEach(function (b) { b.visible = !cfg.wings && currentPet !== 'robot' && currentPet !== 'panda'; });
          pivot.userData.armMesh.material = cfg.darkLimbs ? furDarkMat : furMat;
          pivot.userData.pawMesh.material = cfg.darkLimbs ? furDarkMat : creamMat;
        });
        [footL, footR].forEach(function (pivot) {
          pivot.userData.footMesh.visible = !cfg.wings;
          pivot.userData.toes.forEach(function (t) { t.visible = !cfg.wings && currentPet !== 'robot'; });
          pivot.userData.legMesh.material = cfg.darkLimbs ? furDarkMat : furMat;
          pivot.userData.footMesh.material = cfg.darkLimbs ? furDarkMat : creamMat;
          pivot.scale.set(1, 1, cfg.footScaleZ || 1);
        });
        petRoot.traverse(function (obj) {
          if (obj.userData && obj.userData.pet) obj.visible = obj.userData.pet === currentPet;
        });
      }

      applyPetVisual('cat');

      /* ================= particles ================= */
      function spriteTex(draw) {
        return canvasTex(96, 96, function (g) { draw(g); });
      }
      var TEX = {
        heart: spriteTex(function (g) {
          g.fillStyle = '#f2607e'; g.beginPath();
          g.moveTo(48, 84); g.bezierCurveTo(6, 54, 10, 14, 32, 14);
          g.bezierCurveTo(43, 14, 48, 22, 48, 30); g.bezierCurveTo(48, 22, 53, 14, 64, 14);
          g.bezierCurveTo(86, 14, 90, 54, 48, 84); g.fill();
          g.fillStyle = 'rgba(255,255,255,.55)'; g.beginPath(); g.ellipse(32, 32, 9, 6, -0.6, 0, 7); g.fill();
        }),
        star: spriteTex(function (g) {
          g.fillStyle = '#ffd166'; g.beginPath();
          for (var i = 0; i < 10; i++) {
            var a = -Math.PI / 2 + i * Math.PI / 5, r = i % 2 ? 17 : 40;
            var x = 48 + Math.cos(a) * r, y = 48 + Math.sin(a) * r;
            if (i === 0) g.moveTo(x, y); else g.lineTo(x, y);
          }
          g.closePath(); g.fill();
        }),
        note: spriteTex(function (g) {
          g.fillStyle = '#7fe0cf'; g.font = '900 68px Nunito, sans-serif';
          g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillText('♪', 48, 52);
        }),
        zzz: spriteTex(function (g) {
          g.fillStyle = '#bcd8ff'; g.font = '900 64px "Baloo 2", Nunito, sans-serif';
          g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillText('Z', 48, 50);
        }),
        drop: spriteTex(function (g) {
          g.fillStyle = '#7ec8e8'; g.beginPath();
          g.moveTo(48, 8); g.bezierCurveTo(70, 44, 78, 58, 78, 68);
          g.bezierCurveTo(78, 84, 64, 92, 48, 92); g.bezierCurveTo(32, 92, 18, 84, 18, 68);
          g.bezierCurveTo(18, 58, 26, 44, 48, 8); g.fill();
          g.fillStyle = 'rgba(255,255,255,.6)'; g.beginPath(); g.ellipse(38, 66, 7, 11, 0.3, 0, 7); g.fill();
        }),
        spark: spriteTex(function (g) {
          g.fillStyle = '#fff0b3'; g.beginPath();
          g.moveTo(48, 4); g.quadraticCurveTo(54, 40, 92, 48); g.quadraticCurveTo(54, 56, 48, 92);
          g.quadraticCurveTo(42, 56, 4, 48); g.quadraticCurveTo(42, 40, 48, 4); g.fill();
        }),
        question: spriteTex(function (g) {
          g.fillStyle = '#c9b8f2'; g.font = '900 72px Nunito, sans-serif';
          g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillText('?', 48, 52);
        }),
        crumb: spriteTex(function (g) {
          g.fillStyle = '#d98a4a'; g.beginPath(); g.arc(48, 48, 26, 0, 7); g.fill();
          g.fillStyle = '#b8642f'; g.beginPath(); g.arc(38, 40, 7, 0, 7); g.arc(58, 56, 6, 0, 7); g.fill();
        })
      };
      var particles = [];
      function spawn(type, pos, opts) {
        opts = opts || {};
        var sp = new THREE.Sprite(new THREE.SpriteMaterial({ map: TEX[type], transparent: true, depthWrite: false }));
        sp.position.copy(pos);
        var s = opts.size || rand(0.22, 0.36);
        sp.scale.set(s, s, 1);
        scene.add(sp);
        particles.push({
          sp: sp, life: 0, max: opts.life || rand(1.1, 1.7),
          vx: opts.vx != null ? opts.vx : rand(-0.5, 0.5),
          vy: opts.vy != null ? opts.vy : rand(0.9, 1.5),
          vz: opts.vz != null ? opts.vz : rand(-0.25, 0.25),
          grav: opts.grav || 0, size: s, grow: opts.grow || 0,
          sway: rand(0, Math.PI * 2)
        });
      }
      function burst(type, count, yOff, opts) {
        var base = petRoot.position.clone(); base.y += (yOff == null ? 2.15 : yOff);
        for (var i = 0; i < count; i++) {
          var p = base.clone();
          p.x += rand(-0.45, 0.45); p.y += rand(-0.15, 0.3); p.z += rand(-0.2, 0.35);
          spawn(type, p, opts);
        }
      }
      function updateParticles(dt, t) {
        for (var i = particles.length - 1; i >= 0; i--) {
          var p = particles[i];
          p.life += dt;
          if (p.life >= p.max) {
            scene.remove(p.sp); p.sp.material.dispose();
            particles.splice(i, 1); continue;
          }
          p.vy -= p.grav * dt;
          p.sp.position.x += (p.vx + Math.sin(t * 3 + p.sway) * 0.18) * dt;
          p.sp.position.y += p.vy * dt;
          p.sp.position.z += p.vz * dt;
          var k = p.life / p.max;
          p.sp.material.opacity = k < 0.15 ? k / 0.15 : 1 - Math.max(0, (k - 0.55) / 0.45);
          var s = p.size * (1 + p.grow * k);
          p.sp.scale.set(s, s, 1);
          p.sp.material.rotation = Math.sin(t * 2.4 + p.sway) * 0.35;
        }
      }

      /* ================= sound ================= */
      var audioCtx = null, soundOn = true;
      function ensureAudio() {
        if (!soundOn) return;                    /* Quilt: silent unless the learner turns sound on */
        if (!audioCtx) {
          try { audioCtx = new (window.AudioContext || window.webkitAudioContext)(); } catch (e) { audioCtx = null; }
        }
        if (audioCtx && audioCtx.state === 'suspended') audioCtx.resume();
      }
      function tone(freq, dur, type, gain, delay, slideTo) {
        if (!soundOn || !audioCtx) return;
        var t0 = audioCtx.currentTime + (delay || 0);
        var osc = audioCtx.createOscillator(), g = audioCtx.createGain();
        osc.type = type || 'sine'; osc.frequency.setValueAtTime(freq, t0);
        if (slideTo) osc.frequency.exponentialRampToValueAtTime(slideTo, t0 + dur);
        g.gain.setValueAtTime(0.0001, t0);
        g.gain.exponentialRampToValueAtTime(gain || 0.08, t0 + 0.02);
        g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
        osc.connect(g); g.connect(audioCtx.destination);
        osc.start(t0); osc.stop(t0 + dur + 0.05);
      }
      function munch() {
        if (!soundOn || !audioCtx) return;
        var t0 = audioCtx.currentTime;
        var len = audioCtx.sampleRate * 0.09;
        var buf = audioCtx.createBuffer(1, len, audioCtx.sampleRate);
        var data = buf.getChannelData(0);
        for (var i = 0; i < len; i++) data[i] = (Math.random() * 2 - 1) * (1 - i / len);
        var src = audioCtx.createBufferSource(); src.buffer = buf;
        var filter = audioCtx.createBiquadFilter(); filter.type = 'lowpass'; filter.frequency.value = 700;
        var g = audioCtx.createGain(); g.gain.value = 0.16;
        src.connect(filter); filter.connect(g); g.connect(audioCtx.destination);
        src.start(t0);
      }
      var SFX = {
        happy: function () { [523, 659, 784, 1047].forEach(function (f, i) { tone(f, 0.22, 'triangle', 0.09, i * 0.09); }); },
        sad: function () { tone(392, 0.35, 'sine', 0.07, 0, 311); tone(311, 0.5, 'sine', 0.06, 0.3, 262); },
        sick: function () { tone(220, 0.6, 'sine', 0.06, 0, 185); tone(196, 0.7, 'sine', 0.05, 0.5, 165); },
        pop: function () { tone(660, 0.12, 'sine', 0.07, 0, 990); },
        purr: function () { for (var i = 0; i < 6; i++) tone(90 + (i % 2) * 18, 0.11, 'triangle', 0.05, i * 0.1); },
        sleep: function () { tone(440, 0.5, 'sine', 0.045, 0, 349); tone(349, 0.7, 'sine', 0.04, 0.45, 294); },
        wake: function () { tone(523, 0.2, 'triangle', 0.07, 0, 784); tone(784, 0.3, 'triangle', 0.07, 0.16, 1047); },
        study: function () { tone(587, 0.25, 'sine', 0.05); tone(880, 0.35, 'sine', 0.045, 0.18); },
        dance: function () { [523, 587, 659, 784, 659, 784, 880, 1047].forEach(function (f, i) { tone(f, 0.18, 'square', 0.028, i * 0.16); }); },
        step: function () { tone(rand(180, 220), 0.06, 'sine', 0.018, 0, 140); }
      };

      /* ================= state machine ================= */
      var LINES = {
        idle: ['Hi! I’m {name}. Ready when you are.', 'Small steps every day. That’s how it sticks.', 'Tap the floor and I’ll walk there.', 'What shall we practise today?'],
        walk: ['On my way!', 'Just stretching my legs.'],
        eat: ['Reviews are my favourite snack. They keep old topics fresh.', 'Nom. Revisiting a topic makes it stick.'],
        study: ['Reading along with you.', 'One idea at a time.'],
        happy: ['Yes! That’s right.', 'Nicely done!', 'You got it.'],
        sad: ['Not yet, and that’s fine. A mistake shows where to look.', 'Close. Let’s look at it again together.'],
        sick: ['I feel a bit rusty. A short review would help.', 'Topics we don’t practise fade. A quick review brings them back.'],
        sleep: ['Taking a short break. Rest helps memory too.', 'Zzz…'],
        dance: ['A streak! Consistency pays off.', 'Look at us go!'],
        pet: ['Hehe, that tickles.', 'Thanks! Back to it?'],
        hungry: ['A review is due. That’s my kind of snack.', 'Some topics are ready for a quick review.'],
        cry: ['That one was hard. We’ll take it slower.'],
        love: ['You’re doing really well.', 'Best study buddy ever.'],
        wake: ['I’m up! Where were we?'],
        think: ['Hmm, let me think. Break it into small pieces.', 'What do we already know here?'],
        wave: ['Hello! Ready to learn something today?', 'Hi there! Good to see you.']
      };
      var PILL = {
        idle: ['Idle', '#ffd166', '#5b3a08'], walk: ['Walking', '#8fe3cf', '#0c463c'],
        eat: ['Eating', '#ffb38a', '#6b3410'], study: ['Studying', '#bcd8ff', '#1d3f66'],
        happy: ['Happy!', '#a8e063', '#2c5210'], sad: ['Sad', '#b8c4ce', '#33413c'],
        sick: ['Unwell', '#c3d18a', '#3d4a14'], sleep: ['Sleeping', '#9b8fd4', '#2c2450'],
        dance: ['Dancing!', '#f6a8b8', '#6b1f35'],
        think: ['Thinking…', '#c9b8f2', '#3d2c66'], wave: ['Waving hello', '#ffd9a8', '#6b4510']
      };
      PILL.cry = ['Crying', '#b8c4ce', '#33413c']; PILL.love = ['Loving it', '#f6a8b8', '#6b1f35']; PILL.hungry = ['Hungry', '#ffd9a8', '#6b4510'];
      var MOUTH_FOR = { idle: 'smile', walk: 'smile', eat: 'grin', study: 'o', happy: 'grin', sad: 'frown', sick: 'wobble', sleep: 'o', dance: 'grin', think: 'o', wave: 'grin', cry: 'frown', love: 'smile', hungry: 'o' };

      var state = 'idle', stateT = 0, elapsed = 0;
      var actionToken = 0;
      var schedule = [];
      var moveTarget = null, moveSpeed = 1.7, onArrive = null, faceAngle = null;
      var walkPhase = 0, stepSide = 0;
      var meters = { memory: 72, energy: 80, tummy: 58 };
      var squash = 0, squashV = 0;
      var lookYaw = 0, lookYawTarget = 0, lookTimer = 0;
      var blinkTimer = rand(1.5, 3.5), blinkPhase = 0;
      var earTwitch = 0, earTwitchTimer = rand(2, 5);
      var particleTimer = 0;
      var idleTimer = 0, idleLineTimer = 14;
      var sickWarned = false;

      var pose = { ear: 0, headPitch: 0, headTilt: 0, armL: 0, armR: 0, armFwd: 0, lean: 0, sit: 0, lie: 0, eye: 1, brow: 0, tail: 1, sick: 0 };
      var POSES = {
        idle:  { ear: 0,    headPitch: 0,    headTilt: 0,    armL: 0,    armR: 0,    armFwd: 0,   lean: 0,    sit: 0, lie: 0, eye: 1,    brow: 0,    tail: 1,   sick: 0 },
        walk:  { ear: 0.08, headPitch: 0.04, headTilt: 0,    armL: 0,    armR: 0,    armFwd: 0,   lean: 0.1,  sit: 0, lie: 0, eye: 1,    brow: 0,    tail: 1.6, sick: 0 },
        eat:   { ear: 0.15, headPitch: 0.5,  headTilt: 0,    armL: 0.25, armR: 0.25, armFwd: 0.7, lean: 0.3,  sit: 0.55, lie: 0, eye: 0.55, brow: -0.2, tail: 2.2, sick: 0 },
        study: { ear: 0.05, headPitch: 0.38, headTilt: 0.1,  armL: 0.15, armR: 0.15, armFwd: 0.95, lean: 0.22, sit: 1, lie: 0, eye: 0.9,  brow: 0.25, tail: 0.5, sick: 0 },
        happy: { ear: -0.25, headPitch: -0.12, headTilt: 0,  armL: 1,    armR: 1,    armFwd: 0,   lean: -0.06, sit: 0, lie: 0, eye: 1,    brow: -0.5, tail: 3,   sick: 0 },
        sad:   { ear: 0.95, headPitch: 0.42, headTilt: 0.12, armL: 0,    armR: 0,    armFwd: 0.15, lean: 0.24, sit: 0.8, lie: 0, eye: 0.45, brow: 0.8,  tail: 0.15, sick: 0 },
        sick:  { ear: 1,    headPitch: 0.34, headTilt: 0.22, armL: 0,    armR: 0,    armFwd: 0.2, lean: 0.3,  sit: 0.45, lie: 0, eye: 0.35, brow: 0.6,  tail: 0.1, sick: 1 },
        sleep: { ear: 0.55, headPitch: 0.15, headTilt: 0,    armL: 0.2,  armR: 0.2,  armFwd: 0.3, lean: 0,    sit: 0, lie: 1, eye: 0.05, brow: -0.2, tail: 0.25, sick: 0 },
        dance: { ear: -0.2, headPitch: -0.08, headTilt: 0,   armL: 0.9,  armR: 0.9,  armFwd: 0,   lean: -0.04, sit: 0, lie: 0, eye: 1,    brow: -0.5, tail: 3.2, sick: 0 },
        think: { ear: 0.2,  headPitch: 0.14, headTilt: 0.3,  armL: 0.1,  armR: 0.4,  armFwd: 0.75, lean: 0.12, sit: 0.4, lie: 0, eye: 0.75, brow: 0.45, tail: 0.4, sick: 0 },
        wave:  { ear: -0.15, headPitch: -0.06, headTilt: 0.14, armL: 0,  armR: 1,    armFwd: 0,   lean: -0.03, sit: 0, lie: 0, eye: 1,    brow: -0.4, tail: 2.2, sick: 0 },
        love:  { ear: -0.2, headPitch: -0.04, headTilt: 0.22, armL: 0.35, armR: 0.35, armFwd: 0.45, lean: 0,  sit: 0, lie: 0, eye: 1,    brow: -0.45, tail: 2.6, sick: 0 },
        hungry:{ ear: 0.5,  headPitch: 0.12, headTilt: 0.18, armL: 0.05, armR: 0.05, armFwd: 0.6, lean: 0.14, sit: 0.6, lie: 0, eye: 0.8,  brow: 0.6,  tail: 0.4, sick: 0 }
      };
      POSES.cry = POSES.sad;
      if (SOLO) POSES.sleep = { ear: 0.5, headPitch: 0.5, headTilt: 0.12, armL: 0.15, armR: 0.15, armFwd: 0.35, lean: 0.18, sit: 1, lie: 0, eye: 0.05, brow: -0.2, tail: 0.25, sick: 0 };

      function petName() { return NAME || petCfg().name; }
      function setSpeech(text, own) {
        post({ event: 'say', text: String(text).replace(/\{name\}/g, petName()), own: !!own });
      }
      function say(key) { setSpeech(pick(LINES[key])); }


      function setState(next, opts) {
        opts = opts || {};
        state = next; stateT = 0; particleTimer = 0;
        post({ event: 'state', state: next, label: (PILL[next] || PILL.idle)[0] });
        var mouth = MOUTH_FOR[next] || 'smile';
        if (currentPet === 'robot' && mouth === 'grin') mouth = 'smile'; /* glowing smile, no tongue */
        Object.keys(mouths).forEach(function (k) { mouths[k].visible = k === mouth && currentPet !== 'owl'; });
        if (bunnyTeeth) bunnyTeeth.visible = currentPet === 'bunny' && (mouth === 'smile' || mouth === 'grin');
        var happyEyes = next === 'happy' || next === 'dance' || next === 'love';
        happyEyeL.visible = happyEyeR.visible = happyEyes;
        eyeL.visible = eyeR.visible = !happyEyes;
        icePack.visible = next === 'sick';
        if (!opts.quiet && LINES[next]) say(next);
      }

      function later(sec, fn) {
        if (STILL) return;                       /* a still holds its expression */
        var token = actionToken;
        schedule.push({ t: elapsed + sec, fn: fn, token: token });
      }
      function newAction() { actionToken++; moveTarget = null; onArrive = null; faceAngle = SOLO ? 0 : null; hideProps(); if (petRoot.position.y > 0 && !dragging) petRoot.position.y = 0; }

      function walkTo(x, z, speed, arriveFn, face) {
        moveTarget = new THREE.Vector3(clamp(x, -BOUND.x, BOUND.x), 0, clamp(z, BOUND.zMin, BOUND.zMax));
        if (STILL) { petRoot.position.copy(moveTarget); moveTarget = null; faceAngle = face == null ? 0 : face; if (arriveFn) arriveFn(); return; }
        moveSpeed = speed || 1.7;
        onArrive = arriveFn || null;
        faceAngle = face == null ? null : face;
        if (state !== 'sick') setState('walk', { quiet: true });
      }
      function angleTo(x, z) {
        return Math.atan2(x - petRoot.position.x, z - petRoot.position.z);
      }

      /* ---- actions ---- */
      function goIdle(speechKey) {
        setState('idle', { quiet: !speechKey });
        if (speechKey) say(speechKey);
        idleTimer = 0; hideProps();
        if (SOLO) faceAngle = 0;                 /* turn back to the learner */
      }
      function doWalk(x, z) {
        newAction(); ensureAudio();
        var tx = x == null ? wanderX() : x;
        var tz = z == null ? wanderZ() : z;
        if (!SOLO) say('walk');
        SFX.pop();
        walkTo(tx, tz, 1.75, function () { goIdle(); });
      }
      function doFeed() {
        newAction(); ensureAudio();
        if (SOLO) placeProp(bowlGroup, BOWL_POS, 0, 1.0);   /* in front, so the pet eats facing the learner */
        var spot = SOLO ? new THREE.Vector3(BOWL_POS.x, 0, BOWL_POS.z - 0.85)
                        : new THREE.Vector3(BOWL_POS.x - 0.95, 0, BOWL_POS.z - 0.55);
        setSpeech('Review time!');
        walkTo(spot.x, spot.z, 2.1, function () {
          faceAngle = angleTo(BOWL_POS.x, BOWL_POS.z);
          setState('eat'); SFX.pop();
          var bites = 0;
          (function bite() {
            if (state !== 'eat') return;
            munch(); bites++;
            burst('crumb', 3, 1.55, { vy: rand(0.2, 0.7), vx: rand(-0.7, 0.7), grav: 3.2, size: 0.13, life: 0.7 });
            if (bites % 3 === 0) burst('heart', 1, 2.1, { size: 0.24 });
            foodGroup.scale.setScalar(Math.max(0.35, 1 - bites * 0.09));
            if (bites < 9) later(0.48, bite);
          })();
          later(4.8, function () {
            meters.tummy = clamp(meters.tummy + 42, 0, 100);
            meters.memory = clamp(meters.memory + 16, 0, 100);
            meters.energy = clamp(meters.energy + 6, 0, 100);
            sickWarned = false;
            foodGroup.scale.setScalar(1);
            setState('happy', { quiet: true });
            setSpeech('Reviewed and remembered.');
            burst('heart', 6); burst('star', 4); SFX.happy();
            squashV -= 2.2;
            later(2.6, function () { goIdle(); });
          });
        });
      }
      function doStudy() {
        newAction(); ensureAudio();
        if (SOLO) placeProp(bookGroup, BOOK_POS, 0, 0.85);
        var spot = new THREE.Vector3(BOOK_POS.x, 0, BOOK_POS.z - 0.95);
        setSpeech('Study time. I’ll read along.');
        walkTo(spot.x, spot.z, 1.8, function () {
          faceAngle = 0.12;
          setState('study'); SFX.study();
          later(9, function () {
            meters.memory = clamp(meters.memory + 10, 0, 100);
            setState('happy', { quiet: true });
            setSpeech('Good session!');
            burst('spark', 7); SFX.happy();
            later(2.4, function () { goIdle(); });
          });
        });
      }
      function doHappy(customLine, dur) {
        newAction(); ensureAudio();
        setState('happy');
        if (customLine) setSpeech(customLine);
        burst('heart', 7); burst('star', 6); SFX.happy();
        squashV -= 2.6;
        meters.memory = clamp(meters.memory + 4, 0, 100);
        later(dur || 3, function () { goIdle(); });
      }
      function doSad(customLine, dur) {
        newAction(); ensureAudio();
        setState('sad');
        if (customLine) setSpeech(customLine);
        SFX.sad();
        later(dur || 5, function () { goIdle(); });
      }
      function doSick() {
        newAction(); ensureAudio();
        setState('sick'); SFX.sick();
        meters.memory = clamp(meters.memory - 22, 4, 100);
        meters.energy = clamp(meters.energy - 18, 5, 100);
        /* weak shuffle in a small circle */
        var a = Math.random() * Math.PI * 2;
        later(1.6, function () {
          if (state !== 'sick') return;
          walkTo(petRoot.position.x + Math.cos(a) * 1.1, petRoot.position.z + Math.sin(a) * 0.8, 0.55, function () {
            if (state === 'sick') setState('sick', { quiet: true });
          });
        });
        later(10, function () {
          setState('sad', { quiet: true });
          setSpeech('Still a bit rusty. A short review would help.');
          later(4, function () { goIdle(); });
        });
      }
      function doMood(next, line, dur) {
        newAction(); ensureAudio();
        setState(next);
        if (line) setSpeech(line, true);
        if (next === 'love') { burst('heart', 6, 2.1); SFX.purr(); squashV -= 1.6; }
        if (next === 'cry') SFX.sad();
        later(dur || 4.5, function () { goIdle(); });
      }
      function doDance() {
        newAction(); ensureAudio();
        setState('dance'); SFX.dance();
        meters.energy = clamp(meters.energy - 5, 0, 100);
        later(6.5, function () { goIdle(); });
      }
      function doSleep() {
        if (state === 'sleep') { doWake(); return; }
        newAction(); ensureAudio();
        setSpeech('Time for a short rest.');
        if (SOLO) { newAction(); faceAngle = 0; setState('sleep'); SFX.sleep(); return; }
        var spot = new THREE.Vector3(BED_POS.x + 0.15, 0, BED_POS.z + 0.1);
        walkTo(spot.x, spot.z, 1.5, function () {
          faceAngle = 0.45;
          petRoot.position.y = 0.42;
          setState('sleep'); SFX.sleep();
        });
      }
      function doWake() {
        newAction(); ensureAudio();
        petRoot.position.y = 0;
        setState('happy', { quiet: true });
        say('wake'); SFX.wake();
        burst('spark', 5); squashV -= 2;
        later(2.2, function () { goIdle(); });
      }
      function doPet() {
        ensureAudio();
        if (state === 'sleep') {
          setSpeech('Zzz… five more minutes…');
          burst('zzz', 2, 2.0, { size: 0.34, vy: 0.55, grow: 0.7, life: 2 });
          return;
        }
        newAction();
        setState('happy', { quiet: true });
        say('pet'); SFX.purr();
        burst('heart', 8, 2.0);
        squashV -= 3;
        later(2.4, function () { goIdle(); });
      }

      function doThink(customLine) {
        newAction(); ensureAudio();
        setState('think');
        if (customLine) setSpeech(customLine);
        SFX.study();
        later(4.5, function () { goIdle(); });
      }
      function doWave(customLine) {
        newAction(); ensureAudio();
        setState('wave');
        if (customLine) setSpeech(customLine);
        burst('spark', 4, 2.3, { size: 0.22 });
        SFX.pop();
        later(2.8, function () { goIdle(); });
      }
      var PET_GREETINGS = {
        cat: 'Hi, I’m Momo the cat! I cheer the loudest when you recall.',
        puppy: 'Woof! I’m Biscuit! Revision walks are my favourite walks!',
        owl: 'Hoot hoot. I’m Hoot — stuck? I always have a hint ready.',
        panda: 'Hello, I’m Bao. We learn calmly, and we rest properly too.',
        bunny: 'Hop hop! I’m Clover. Ready for a harder question?',
        robot: 'Beep! I’m Muse, your robot explainer. Ask me anything.'
      };
      function doSetPet(key, quiet) {
        if (!PETS[key]) return;
        var wasSleeping = state === 'sleep';
        newAction();
        petRoot.position.y = 0;
        applyPetVisual(key);
        /* refresh mouth/eyes for the new pet */
        var keepState = wasSleeping ? 'idle' : state;
        setState(keepState, { quiet: true });
        if (!quiet) {
          doWave();
          burst('heart', 5, 2.2);
          squashV -= 2;
        }
      }
      /* ================= Quilt API ================= */
      var ALIAS = { dog: 'puppy', rabbit: 'bunny', bot: 'robot', muse: 'owl' };
      function wanderX() {
        if (SOLO && ZONE) return fracToX(rand(ZONE[0], ZONE[1]));
        if (SOLO) { var nx = petRoot.position.x + (Math.random() < 0.5 ? -1 : 1) * rand(0.6, 1.6); return clamp(nx, -BOUND.x, BOUND.x); }
        return rand(-BOUND.x * 0.75, BOUND.x * 0.75);
      }
      function wanderZ() { return SOLO ? rand(0, 0.3) : rand(-2.4, 3.4); }
      function fracToX(f) { return (clamp(f, 0, 1) * 2 - 1) * BOUND.x; }
      function xToFrac(x) { return clamp((x / BOUND.x + 1) / 2, 0, 1); }
      function setMood(mood, line) {
        ensureAudio();
        if (state === 'sleep' && mood !== 'sleep' && mood !== 'sleeping') petRoot.position.y = 0;
        switch (String(mood || 'idle').toLowerCase()) {
          case 'happy': case 'laughing': doHappy(line); break;
          case 'sad': doSad(line, 4); break;
          case 'cry': case 'crying': doMood('cry', line, 5); break;
          case 'terrible': case 'sick': case 'weak': doSick(); if (line) setSpeech(line, true); break;
          case 'thinking': case 'think': doThink(line); break;
          case 'eat': case 'eating': case 'feed': doFeed(); break;
          case 'sleeping': case 'sleep': if (state !== 'sleep') doSleep(); break;
          case 'wake': if (state === 'sleep') doWake(); break;
          case 'dancing': case 'dance': case 'celebrate': doDance(); if (line) setSpeech(line, true); break;
          case 'waving': case 'wave': case 'hello': doWave(line); break;
          case 'studying': case 'study': doStudy(); break;
          case 'love': doMood('love', line, 4); break;
          case 'hungry': doMood('hungry', line, 6); break;
          case 'walking': case 'walk': doWalk(); break;
          default: newAction(); goIdle(); if (line) setSpeech(line, true);
        }
      }

      /* day / night: eases the room's light over ~1.4 s (the theme switch's eclipse plays at the same time) */
      var night = 0, nightTarget = 0;
      var SUN_DAY = new THREE.Color(0xffe3b3), SUN_NIGHT = new THREE.Color(0xa9b8ff);
      function setTheme(dark, instant) { nightTarget = dark ? 1 : 0; if (instant) night = nightTarget; }
      function applyNight() {
        var n = night;
        if (!SOLO) {
          scene.background.copy(DAY_BG).lerp(NIGHT_BG, n);
          scene.fog.color.copy(scene.background);
          if (skyMat) { var want = n > 0.5 ? nightSkyTex : daySkyTex; if (skyMat.map !== want) { skyMat.map = want; skyMat.needsUpdate = true; } }
          lampLight.intensity = 14 + n * 16;
          renderer.toneMappingExposure = 1.2 - n * 0.12;
        }
        hemi.intensity = 1.05 - n * (SOLO ? 0.25 : 0.6);
        if (grassNight) grassNight(n);
        sun.intensity = 2.1 - n * (SOLO ? 0.5 : 1.45);
        sun.color.copy(SUN_DAY).lerp(SUN_NIGHT, n);
        rim.intensity = 0.7 + n * (SOLO ? 0.9 : 0.4);
        if (groundCatcher) groundCatcher.material.opacity = 0.17 + n * 0.15;
      }

      var api = {
        setPet: function (key) { doSetPet(ALIAS[key] || key, true); },
        setName: function (n) { NAME = String(n || '').slice(0, 20); },
        setMood: setMood,
        walkTo: function (v) { if (v == null) return; if (typeof v === 'number') doWalk(fracToX(v), wanderZ()); else doWalk(v.x, v.z); },
        walkBy: function (d) { newAction(); goIdle(); doWalk(clamp(petRoot.position.x + d * BOUND.x, -BOUND.x, BOUND.x), petRoot.position.z); },
        place: function (f) { newAction(); petRoot.position.x = fracToX(f); goIdle(); },
        tap: function () { doPet(); },
        dragStart: function () { dragging = true; newAction(); setState('wave', { quiet: true }); post({ event: 'grab' }); },
        dragTo: function (v) {
          if (!dragging || !v) return;
          raycaster.setFromCamera(new THREE.Vector2(v.x * 2 - 1, -(v.y * 2 - 1)), camera);
          var hit = new THREE.Vector3(), plane = new THREE.Plane(new THREE.Vector3(0, 0, 1), -petRoot.position.z);
          if (raycaster.ray.intersectPlane(plane, hit)) petRoot.position.x = clamp(hit.x, -BOUND.x, BOUND.x);
          petRoot.position.y = 0.25;
        },
        dragEnd: function () {
          if (!dragging) return;
          dragging = false; petRoot.position.y = 0; squashV -= 2.4; goIdle();
          post({ event: 'moved', x: xToFrac(petRoot.position.x) });
        },
        wander: function (on) { WANDER = !!on && !STILL; },
        hold: function (on) { HELD = !!on; },
        zone: function (z) { ZONE = z && z.length === 2 ? [clamp(+z[0], 0, 1), clamp(+z[1], 0, 1)] : null; },
        theme: function (v) { setTheme(v === 'dark'); },
        sound: function (on) { soundOn = !!on; if (soundOn) ensureAudio(); },
        setMemory: function (v) { meters.memory = clamp(v <= 1 ? v * 100 : v, 0, 100); },
        setMeters: function (m) { ['memory', 'energy', 'tummy'].forEach(function (k) { if (m && m[k] != null) meters[k] = clamp(m[k] <= 1 ? m[k] * 100 : m[k], 0, 100); }); },
        resetCamera: function () { if (!SOLO) { camera.position.copy(CAM_HOME); controls.target.copy(TGT_HOME); } },
        pause: function () { running = false; },
        resume: function () { if (!running) { running = true; lastFrame = performance.now(); requestAnimationFrame(animate); } },
        getState: function () { return { pet: currentPet, mood: state, memory: Math.round(meters.memory), energy: Math.round(meters.energy), tummy: Math.round(meters.tummy) }; }
      };
      window.QuiltPet = api;
      window.addEventListener('message', function (e) {
        if (e.origin !== location.origin || e.source !== window.parent) return;
        var d = e.data;
        if (!d || d.type !== 'quilt-pet' || !d.action || !Object.prototype.hasOwnProperty.call(api, d.action)) return;
        if (d.action === 'setMood') api.setMood(d.value, d.text); else api[d.action](d.value);
      });

      /* ================= pointer: drag the pet, tap it, tap the floor ================= */
      var raycaster = new THREE.Raycaster();
      var groundPlane = new THREE.Plane(new THREE.Vector3(0, 1, 0), 0);
      var pointerDown = null, dragging = false;
      function ndcOf(e) {
        return new THREE.Vector2((e.clientX / window.innerWidth) * 2 - 1, -(e.clientY / window.innerHeight) * 2 + 1);
      }
      function hitsPet(e) { raycaster.setFromCamera(ndcOf(e), camera); return raycaster.intersectObject(petRoot, true).length > 0; }
      container.addEventListener('pointerdown', function (e) {
        if (e.button !== 0) return;
        ensureAudio();
        var onPet = hitsPet(e);
        pointerDown = { x: e.clientX, y: e.clientY, t: performance.now(), onPet: onPet, id: e.pointerId };
        if (onPet) { controls.enabled = false; try { container.setPointerCapture(e.pointerId); } catch (err) { /* ok */ } }
      }, true);
      container.addEventListener('pointermove', function (e) {
        if (!pointerDown || !pointerDown.onPet) return;
        var dx = e.clientX - pointerDown.x, dy = e.clientY - pointerDown.y;
        if (!dragging && Math.sqrt(dx * dx + dy * dy) < 6) return;
        if (!dragging) {
          dragging = true; newAction(); setState('wave', { quiet: true });
          document.body.style.cursor = 'grabbing'; post({ event: 'grab' });
        }
        raycaster.setFromCamera(ndcOf(e), camera);
        var p = new THREE.Vector3();
        if (raycaster.ray.intersectPlane(groundPlane, p)) {
          petRoot.position.x = clamp(p.x, -BOUND.x, BOUND.x);
          if (!SOLO) petRoot.position.z = clamp(p.z, BOUND.zMin, BOUND.zMax);
          petRoot.position.y = 0.32;
        }
      });
      function release(e) {
        if (!pointerDown) return;
        var pd = pointerDown; pointerDown = null;
        if (!SOLO) controls.enabled = true;
        if (dragging) {
          dragging = false; document.body.style.cursor = '';
          petRoot.position.y = 0; squashV -= 2.4; goIdle();
          post({ event: 'moved', x: xToFrac(petRoot.position.x) });
          return;
        }
        var dx = e.clientX - pd.x, dy = e.clientY - pd.y;
        if (Math.sqrt(dx * dx + dy * dy) > 7 || performance.now() - pd.t > 450) return;  /* a camera drag */
        if (pd.onPet) { post({ event: 'tap' }); if (!TAP_PARENT) doPet(); return; }
        raycaster.setFromCamera(ndcOf(e), camera);
        var targets = SOLO ? [groundCatcher] : [floor].concat(rugMeshes);
        var floorHits = raycaster.intersectObjects(targets, false);
        if (floorHits.length && !STILL) {
          var p = floorHits[0].point;
          if (!SOLO) {
            var dist = Math.sqrt(p.x * p.x + p.z * p.z);
            if (dist > 5.4) { var s = 5.4 / dist; p.x *= s; p.z *= s; }
            marker.position.set(p.x, 0.05, p.z); markerT = 0;
          }
          if (state === 'sleep') { doWake(); later(1.4, function () { doWalk(p.x, SOLO ? petRoot.position.z : p.z); }); }
          else doWalk(p.x, SOLO ? petRoot.position.z : p.z);
          post({ event: 'moved', x: xToFrac(p.x) });
        }
      }
      container.addEventListener('pointerup', release);
      container.addEventListener('pointercancel', release);
      container.addEventListener('pointermove', function (e) {
        if (pointerDown) return;
        container.style.cursor = hitsPet(e) ? 'grab' : '';
      });

      /* ================= meters (set by Quilt from the learner's real progress) ================= */
      function updateMeters(dt) {
        if (state === 'sleep') meters.energy = clamp(meters.energy + dt * 2.4, 0, 100);
      }

      /* ================= resize ================= */
      var FIT = parseFloat(Q.get('fit')) || 3.1;          /* world units of height visible in solo mode */
      function resize() {
        var w = Math.max(1, window.innerWidth), h = Math.max(1, window.innerHeight);
        renderer.setSize(w, h);
        var leftOld = SOLO && resize.done ? -(FIT / 2) * camera.aspect : null;
        camera.aspect = w / h;
        if (SOLO) {
          if (leftOld != null) petRoot.position.x += -(FIT / 2) * camera.aspect - leftOld;
          resize.done = true;
          camera.fov = 7;                                   /* telephoto: no wide-angle stretch, even in a very wide strip */
          var d = (FIT / 2) / Math.tan(camera.fov * Math.PI / 360);
          var cy = FIT / 2 - 0.62;
          camera.position.set(0, cy + d * 0.2, d);
          camera.near = Math.max(0.1, d - 12); camera.far = d + 30;     /* keep depth precise at the long distance */
          camera.lookAt(0, cy, 0);
          BOUND.x = Math.max(0.2, (FIT / 2) * camera.aspect - 1.25);
          petRoot.position.x = clamp(petRoot.position.x, -BOUND.x, BOUND.x);
          if (moveTarget) moveTarget.x = clamp(moveTarget.x, -BOUND.x, BOUND.x);
          if (typeof layGrass === 'function') layGrass((FIT / 2) * camera.aspect);
        } else {
          camera.fov = camera.aspect < 0.75 ? 54 : camera.aspect < 1.1 ? 47 : 42;
        }
        camera.updateProjectionMatrix();
      }
      window.addEventListener('resize', resize);
      resize();
      if (!SOLO && window.innerWidth < 760) {
        camera.position.set(0.4, 5.4, 13.4);
        CAM_HOME.set(0.4, 5.4, 13.4);
      }

      /* ================= animation ================= */
      var lastFrame = performance.now();
      var tmpColor = new THREE.Color();

      var headV = new THREE.Vector3(), lastPos = { x: -1, y: -1 }, posTimer = 0;
      function animate() {
        if (!running) return;
        requestAnimationFrame(animate);
        var nowMs = performance.now();
        var dt = Math.min((nowMs - lastFrame) / 1000, 0.05);
        lastFrame = nowMs;
        elapsed += dt;
        stateT += dt;

        try {
          /* scheduled callbacks */
          for (var si = schedule.length - 1; si >= 0; si--) {
            if (elapsed >= schedule[si].t) {
              var job = schedule[si];
              schedule.splice(si, 1);
              if (job.token === actionToken) job.fn();
            }
          }

          /* movement */
          var moving = false, speedNow = 0;
          if (moveTarget) {
            var dx = moveTarget.x - petRoot.position.x;
            var dz = moveTarget.z - petRoot.position.z;
            var dist = Math.sqrt(dx * dx + dz * dz);
            if (dist < 0.09) {
              var cb = onArrive; moveTarget = null; onArrive = null;
              if (cb) cb();
            } else {
              moving = true;
              speedNow = moveSpeed * clamp(dist / 0.7, 0.35, 1);
              var targetHeading = Math.atan2(dx, dz);
              petRoot.rotation.y = angleLerp(petRoot.rotation.y, targetHeading, 1 - Math.exp(-dt * 7));
              petRoot.position.x += Math.sin(petRoot.rotation.y) * speedNow * dt;
              petRoot.position.z += Math.cos(petRoot.rotation.y) * speedNow * dt;
              walkPhase += dt * speedNow * (state === 'sick' ? 3.4 : 5.2);
              var side = Math.sin(walkPhase) > 0 ? 1 : -1;
              if (side !== stepSide) { stepSide = side; if (state !== 'sick') SFX.step(); }
            }
          }
          if (!moving && faceAngle != null) {
            petRoot.rotation.y = angleLerp(petRoot.rotation.y, faceAngle, 1 - Math.exp(-dt * 5));
          }

          /* autonomous idle life */
          if (state === 'idle' && !moving) {
            idleTimer += dt;
            idleLineTimer -= dt;
            if (idleLineTimer <= 0) {
              idleLineTimer = rand(16, 26);
              if (!SOLO) { if (meters.tummy < 30) say('hungry'); else say('idle'); }
            }
            if (!reducedMotion && WANDER && !HELD && !dragging && idleTimer > (SOLO ? rand(24, 40) : rand(7, 11))) {
              idleTimer = 0;
              if (Math.random() < (SOLO ? 0.45 : 0.65)) doWalk(wanderX(), wanderZ());
              else { burst('spark', 2, 2.2, { size: 0.2 }); }
            }
          }

          /* pose blending */
          var target = POSES[state] || POSES.idle;
          var k = 1 - Math.exp(-dt * 5.5);
          Object.keys(pose).forEach(function (key) { pose[key] = lerp(pose[key], target[key], k); });

          /* procedural overlays */
          var t = elapsed;
          var breathRate = state === 'sleep' ? 1.5 : 2.6;
          var breath = Math.sin(t * breathRate) * (state === 'sleep' ? 0.03 : 0.016);
          var hopY = 0, spinY = 0, swayZ = 0, danceX = 0;
          var armWaveL = 0, armWaveR = 0, headBob = 0, chew = 0;

          if (moving) {
            hopY = Math.abs(Math.sin(walkPhase)) * (state === 'sick' ? 0.015 : 0.07);
            swayZ = Math.sin(walkPhase) * (state === 'sick' ? 0.1 : 0.055);
            headBob = Math.sin(walkPhase * 2) * 0.03;
          }
          if (state === 'happy') {
            hopY = Math.abs(Math.sin(stateT * 7.5)) * 0.42;
            spinY = Math.sin(Math.min(stateT / 1.6, 1) * Math.PI) * (reducedMotion ? 0.6 : Math.PI * 2) * Math.min(stateT / 1.6, 1);
            armWaveL = Math.sin(t * 14) * 0.35;
            armWaveR = Math.sin(t * 14 + Math.PI) * 0.35;
          }
          if (state === 'dance') {
            hopY = Math.abs(Math.sin(stateT * 6.4)) * 0.22;
            danceX = Math.sin(stateT * 3.2) * 0.34;
            spinY = Math.sin(stateT * 3.2) * 0.55;
            armWaveL = Math.sin(t * 9) * 0.7;
            armWaveR = Math.sin(t * 9 + Math.PI) * 0.7;
            swayZ = Math.sin(stateT * 6.4) * 0.12;
            particleTimer -= dt;
            if (particleTimer <= 0) { particleTimer = 0.55; burst('note', 1, 2.3, { size: 0.34, vy: 0.8 }); }
          }
          if (state === 'wave') {
            hopY = Math.abs(Math.sin(stateT * 5)) * 0.1;
            armWaveR = Math.sin(t * 11) * 0.5;
            swayZ = Math.sin(t * 5.5) * 0.04;
          }
          if (state === 'think') {
            headBob = Math.sin(t * 2.1) * 0.035;
            particleTimer -= dt;
            if (particleTimer <= 0) {
              particleTimer = 1.1;
              burst(Math.random() < 0.55 ? 'question' : 'spark', 1, 2.45, { size: 0.3, vy: 0.55, life: 1.6 });
            }
          }
          if (state === 'eat') {
            chew = Math.sin(t * 11);
            headBob = chew * 0.09;
            armWaveL = armWaveR = Math.sin(t * 11) * 0.12;
          }
          if (state === 'study') {
            headBob = Math.sin(t * 1.7) * 0.045;
            armWaveR = Math.max(0, Math.sin(t * 0.9)) * 0.5; /* page turn */
            if (pageR) pageR.rotation.z = -0.13 - Math.max(0, Math.sin(t * 0.9 - 0.4)) * 0.35;
            particleTimer -= dt;
            if (particleTimer <= 0) { particleTimer = rand(1.6, 2.6); burst('spark', 2, 2.35, { size: 0.22, vy: 0.6 }); }
          }
          if (state === 'love') {
            swayZ = Math.sin(t * 2.4) * 0.05;
            particleTimer -= dt;
            if (particleTimer <= 0) { particleTimer = 0.8; burst('heart', 1, 2.3, { size: 0.24, vy: 0.6 }); }
          }
          if (state === 'hungry') {
            swayZ = Math.sin(t * 13) * 0.012 * Math.max(0, Math.sin(t * 1.4));   /* tummy rumble */
            headBob = Math.sin(t * 1.6) * 0.03;
          }
          if (state === 'sad' || state === 'cry') {
            swayZ = Math.sin(t * 2.2) * 0.02;
            particleTimer -= dt;
            if (state === 'cry' && particleTimer <= 0) {
              particleTimer = 1.15;
              var tearPos = petRoot.position.clone();
              tearPos.y += 1.62;
              tearPos.x += Math.sin(petRoot.rotation.y + 0.5) * 0.3;
              tearPos.z += Math.cos(petRoot.rotation.y + 0.5) * 0.3;
              spawn('drop', tearPos, { size: 0.17, vy: -0.15, vx: 0, vz: 0, grav: 2.4, life: 0.85 });
            }
          }
          if (state === 'sick') {
            swayZ = Math.sin(t * 3.1) * 0.075;
            headBob = Math.sin(t * 3.1 + 1) * 0.04;
            particleTimer -= dt;
            if (particleTimer <= 0) {
              particleTimer = 0.9;
              burst('drop', 1, 2.25, { size: 0.19, vy: 0.25, grav: 1.6, life: 1 });
            }
          }
          if (state === 'sleep') {
            particleTimer -= dt;
            if (particleTimer <= 0) {
              particleTimer = 1.5;
              var zp = petRoot.position.clone(); zp.y += 1.5; zp.x += 0.5;
              spawn('zzz', zp, { size: 0.3, vy: 0.5, vx: 0.22, vz: 0, grow: 0.9, life: 2.4 });
            }
          }

          if (STILL) hopY = 0;                      /* stills keep their feet on the floor */
          /* squash spring */
          squashV += (-squash * 90 - squashV * 9) * dt;
          squash += squashV * dt;
          squash = clamp(squash, -0.35, 0.35);

          /* apply pose */
          var sitY = -pose.sit * 0.3;
          petBody.position.y = sitY + hopY + pose.lie * 0.1;
          petBody.position.x = danceX + pose.lie * 0.55;
          petBody.rotation.z = swayZ + pose.lie * 1.32;
          petBody.rotation.x = pose.lean * 0.55 + (moving ? 0.05 : 0);
          petBody.rotation.y = spinY;
          var squashY = (petBody.userData.baseScaleY || 1) * (1 + breath - squash * 0.55 - pose.sit * 0.05);
          petBody.scale.set(1 + squash * 0.4, squashY, 1 + squash * 0.4);

          /* head: look around when idle */
          lookTimer -= dt;
          if (lookTimer <= 0) {
            lookTimer = rand(1.8, 4);
            lookYawTarget = state === 'idle' || state === 'walk' ? rand(-0.55, 0.55) : 0;
          }
          lookYaw = lerp(lookYaw, lookYawTarget, 1 - Math.exp(-dt * 3));
          head.rotation.y = lookYaw * (1 - pose.lie * 0.7);
          head.rotation.x = pose.headPitch + headBob;
          head.rotation.z = pose.headTilt + Math.sin(t * 1.3) * 0.02 * (state === 'idle' ? 1 : 0.3);

          /* ears */
          earTwitchTimer -= dt;
          if (earTwitchTimer <= 0) { earTwitchTimer = rand(2.5, 6); earTwitch = 1; }
          earTwitch = Math.max(0, earTwitch - dt * 4);
          var twitch = Math.sin(earTwitch * Math.PI * 3) * earTwitch * 0.22;
          earL.rotation.z = 0.16 + pose.ear * 0.85 * earDroopScale + twitch;
          earR.rotation.z = -0.16 - pose.ear * 0.85 * earDroopScale;
          earL.rotation.x = earR.rotation.x = pose.ear * 0.35 * earDroopScale;

          /* arms */
          var swing = moving ? Math.sin(walkPhase) * 0.55 : Math.sin(t * breathRate) * 0.05;
          armL.rotation.z = 0.28 + pose.armL * 2.35 + armWaveL;
          armR.rotation.z = -0.28 - pose.armR * 2.35 - armWaveR;
          armL.rotation.x = -pose.armFwd + swing;
          armR.rotation.x = -pose.armFwd - swing;

          /* feet */
          var footSwing = moving ? Math.sin(walkPhase) * 0.75 : 0;
          footL.rotation.x = footSwing - pose.sit * 1.15 - pose.lie * 0.3;
          footR.rotation.x = -footSwing - pose.sit * 1.15 - pose.lie * 0.3;
          footL.position.z = 0.05 + pose.sit * 0.22;
          footR.position.z = 0.05 + pose.sit * 0.22;

          /* tail */
          tail.rotation.y = Math.sin(t * (2 + pose.tail * 2.4)) * 0.16 * pose.tail;
          tail.rotation.x = Math.sin(t * 1.8) * 0.06 - pose.sit * 0.25;

          /* eyes + blink */
          blinkTimer -= dt;
          if (blinkTimer <= 0) { blinkTimer = rand(1.8, 4.2); blinkPhase = 1; }
          blinkPhase = Math.max(0, blinkPhase - dt * 7);
          var blinkScale = 1 - Math.sin(Math.min(blinkPhase, 1) * Math.PI) * 0.92;
          var eyeScaleY = Math.max(0.06, pose.eye * blinkScale);
          eyeL.scale.y = eyeR.scale.y = eyeScaleY;
          browL.rotation.z = Math.PI / 2 - 0.12 + pose.brow * 0.55;
          browR.rotation.z = Math.PI / 2 + 0.12 - pose.brow * 0.55;
          browL.position.y = browR.position.y = 0.32 - pose.brow * 0.045;

          /* cheeks puff while eating; pale when sick */
          var puff = state === 'eat' ? 1 + Math.max(0, chew) * 0.45 : 1;
          cheekL.scale.set(0.14 * puff, 0.085 * puff, 0.045);
          cheekR.scale.set(0.14 * puff, 0.085 * puff, 0.045);
          cheekMat.opacity = 0.75 - pose.sick * 0.45;
          if (mouths.grin.visible && state === 'eat') {
            mouths.grin.scale.set(1, 0.75 + Math.max(0, chew) * 0.5, 1);
          } else if (mouths.grin.visible) {
            mouths.grin.scale.set(1, 1, 1);
          }

          /* owl beak opens for eating/laughing; robot antenna pulses */
          if (owlBeakLower && currentPet === 'owl') {
            var beakOpen = state === 'eat' ? Math.max(0, chew) * 0.55
              : (state === 'happy' || state === 'dance' || state === 'wave') ? 0.4
              : state === 'sad' || state === 'sick' ? -0.08 : 0.06;
            owlBeakLower.rotation.x = lerp(owlBeakLower.rotation.x, Math.PI - 0.2 + beakOpen, 1 - Math.exp(-dt * 14));
          }
          if (robotAntennaMat && currentPet === 'robot') {
            robotAntennaMat.emissiveIntensity = 1.25 + Math.sin(t * (state === 'think' ? 9 : 3.2)) * 0.65;
          }

          /* sick fur tint */
          tmpColor.copy(currentFurColor).lerp(FUR_SICK, pose.sick);
          furMat.color.copy(tmpColor);

          /* marker ripple */
          if (markerT < 1) {
            markerT += dt * 1.4;
            var ms = 0.6 + markerT * 1.5;
            marker.scale.set(ms, ms, 1);
            marker.material.opacity = 0.9 * (1 - markerT);
          } else marker.material.opacity = 0;

          /* dust drift */
          dust.rotation.y = t * 0.012;
          dust.position.y = Math.sin(t * 0.35) * 0.12;

          updateParticles(dt, t);
          updateMeters(dt);
          if (Math.abs(night - nightTarget) > 0.001) { night += clamp(nightTarget - night, -dt / 1.4, dt / 1.4); applyNight(); }
          if (SOLO) {
            sun.position.set(petRoot.position.x + 2.2, 10, 4); sun.target.position.set(petRoot.position.x, 0, 0);
          } else controls.update();
          posTimer -= dt;
          if (posTimer <= 0) {
            posTimer = 0.1;
            headV.copy(petRoot.position); headV.y += pose.lie > 0.5 ? 1.1 : 2.05; headV.project(camera);
            var px = (headV.x + 1) / 2, py = (1 - headV.y) / 2;
            if (Math.abs(px - lastPos.x) > 0.004 || Math.abs(py - lastPos.y) > 0.004) {
              lastPos.x = px; lastPos.y = py; post({ event: 'pos', x: px, y: py });
            }
          }
        } catch (err) {
          post({ event: 'error', message: String(err.message || err) });
        }
        renderer.render(scene, camera);
      }

      /* start: species, theme, sound and first mood come from the URL; then report ready */
      soundOn = Q.get('sound') === '1';
      var startPet = Q.get('pet');
      if (startPet) doSetPet(ALIAS[startPet] || startPet, true);
      if (Q.get('x') != null) petRoot.position.x = fracToX(parseFloat(Q.get('x')));
      setTheme(Q.get('theme') === 'dark', true); applyNight();
      setState('idle', { quiet: true });
      if (SOLO) faceAngle = 0;
      /* defer the first frame so the page finishes loading before WebGL compiles shaders */
      requestAnimationFrame(function () {
        lastFrame = performance.now(); animate();
        if (Q.get('mood')) setMood(Q.get('mood'));
        post({ event: 'ready', pet: currentPet });
      });
      document.addEventListener('visibilitychange', function () { if (document.hidden) api.pause(); else api.resume(); });
    })();
