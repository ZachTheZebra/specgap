(function () {
  // shortcut: foreignObject snapshot misses some CSS and cross-origin images, and there is no element picker. Upgrade when a caller needs a pixel-true shot or a selector in context.
  var CHANNEL = "specgap-capture";
  var STORAGE = "specgap-capture";
  var script = document.currentScript;
  var endpoint = resolveEndpoint(script);
  var persona = (script && script.dataset.persona) || "";
  var extraContext = (script && script.dataset.context) || "";
  var captures = {};
  var composerWindow = null;

  window.addEventListener("message", function (event) {
    var data = event.data || {};
    if (data.type !== "specgap-request" || !captures[data.id] || !event.source) return;
    event.source.postMessage({ type: "specgap-capture", record: captures[data.id] }, "*");
  });

  var button = document.createElement("button");
  button.type = "button";
  button.textContent = "Feedback";
  button.setAttribute("data-specgap-chrome", "");
  button.style.cssText =
    "position:fixed;right:16px;bottom:16px;z-index:2147483646;padding:8px 12px;font:14px sans-serif";
  button.addEventListener("click", onClick);
  if (document.body) document.body.appendChild(button);
  else document.addEventListener("DOMContentLoaded", function () {
    document.body.appendChild(button);
  });

  function onClick() {
    var id = Math.random().toString(36).slice(2, 10);
    if (!openComposer(id)) {
      snapshot().then(function (shot) {
        publish(record(id, shot));
        var blob = new Blob([composerDocument(id)], { type: "text/html" });
        location.assign(URL.createObjectURL(blob));
      });
      return;
    }
    snapshot().then(function (shot) {
      publish(record(id, shot));
    });
  }

  function record(id, shot) {
    return {
      id: id,
      created: Date.now(),
      endpoint: endpoint,
      page_url: location.href,
      viewport: window.innerWidth + "x" + window.innerHeight,
      screenshot: shot,
      persona: persona || null,
      context: extraContext || null,
    };
  }

  function publish(item) {
    captures[item.id] = item;
    try {
      writeStorage(item);
    } catch (err) {
      try {
        writeStorage(Object.assign({}, item, { screenshot: null }));
      } catch (again) {}
    }
    try {
      var channel = new BroadcastChannel(CHANNEL);
      channel.postMessage(item);
      channel.close();
    } catch (err) {}
    if (composerWindow && !composerWindow.closed) {
      composerWindow.postMessage({ type: "specgap-capture", record: item }, "*");
    }
  }

  function writeStorage(item) {
    var all = {};
    try {
      all = JSON.parse(localStorage.getItem(STORAGE) || "{}");
    } catch (err) {
      all = {};
    }
    var now = Date.now();
    Object.keys(all).forEach(function (key) {
      if (!all[key] || now - all[key].created > 120000) delete all[key];
    });
    all[item.id] = item;
    localStorage.setItem(STORAGE, JSON.stringify(all));
  }

  function openComposer(id) {
    var win = window.open("", "specgap-feedback");
    if (!win) return false;
    composerWindow = win;
    win.document.open();
    win.document.write(composerDocument(id));
    win.document.close();
    win.focus();
    return true;
  }

  function composerDocument(id) {
    return (
      "<!DOCTYPE html><html><head><meta charset='utf-8'><title>Feedback</title><style>" +
      "body{margin:24px;font:15px sans-serif;color:#111;background:#fff}" +
      "main{max-width:720px}canvas{max-width:100%;height:auto;border:1px solid #ccc;cursor:crosshair}" +
      "textarea{width:100%;box-sizing:border-box}button{margin-right:8px}p.quiet{color:#444}" +
      "</style></head><body><main><h1>Send feedback</h1>" +
      "<p class='quiet' id='status'>Taking a snapshot…</p><p class='quiet' id='page'></p>" +
      "<canvas id='shot' hidden></canvas><p><button type='button' id='clear' hidden>Clear mark</button></p>" +
      "<form id='form'><label>What happened?<br>" +
      "<textarea name='description' required maxlength='500' rows='4'></textarea></label>" +
      "<p><button type='submit'>Send</button></p><p id='result'></p></form></main><script>" +
      install.toString() +
      "\ninstall(" +
      JSON.stringify(id) +
      ");<\/script></body></html>"
    );
  }

  function snapshot() {
    return new Promise(function (resolve) {
      try {
        var width = window.innerWidth;
        var height = window.innerHeight;
        var doc = document.documentElement.cloneNode(true);
        doc.querySelectorAll("[data-specgap-chrome], script").forEach(function (node) {
          node.remove();
        });
        doc.setAttribute("xmlns", "http://www.w3.org/1999/xhtml");
        var body = doc.querySelector("body");
        if (body) {
          body.style.transform = "translate(" + -window.scrollX + "px," + -window.scrollY + "px)";
          body.style.transformOrigin = "0 0";
        }
        var serialized = new XMLSerializer().serializeToString(doc);
        var svg =
          '<svg xmlns="http://www.w3.org/2000/svg" width="' +
          width +
          '" height="' +
          height +
          '"><foreignObject x="0" y="0" width="100%" height="100%">' +
          serialized +
          "</foreignObject></svg>";
        var url = URL.createObjectURL(new Blob([svg], { type: "image/svg+xml;charset=utf-8" }));
        var img = new Image();
        var finish = function (value) {
          URL.revokeObjectURL(url);
          resolve(value);
        };
        img.onload = function () {
          try {
            var canvas = document.createElement("canvas");
            canvas.width = width;
            canvas.height = height;
            var context = canvas.getContext("2d");
            context.fillStyle = "#ffffff";
            context.fillRect(0, 0, width, height);
            context.drawImage(img, 0, 0, width, height);
            var data = canvas.toDataURL("image/png");
            finish(data.length > 6000000 ? null : data);
          } catch (err) {
            finish(null);
          }
        };
        img.onerror = function () {
          finish(null);
        };
        img.src = url;
      } catch (err) {
        resolve(null);
      }
    });
  }

  function resolveEndpoint(node) {
    if (node && node.dataset.endpoint) return node.dataset.endpoint;
    if (node && node.src) {
      try {
        return new URL(node.src, location.href).origin + "/feedback";
      } catch (err) {}
    }
    return "http://127.0.0.1:8765/feedback";
  }
})();

function install(id) {
  var CHANNEL = "specgap-capture";
  var STORAGE = "specgap-capture";
  var got = false;
  var record = null;
  var rect = null;
  var drag = null;
  var image = null;
  var canvas = document.getElementById("shot");
  var context = canvas.getContext("2d");
  var status = document.getElementById("status");
  var page = document.getElementById("page");
  var clear = document.getElementById("clear");
  var form = document.getElementById("form");
  var result = document.getElementById("result");

  window.addEventListener("message", function (event) {
    var data = event.data || {};
    if (data.type === "specgap-capture") accept(data.record);
  });
  try {
    var channel = new BroadcastChannel(CHANNEL);
    channel.onmessage = function (event) {
      accept(event.data);
    };
  } catch (err) {}
  if (window.opener) window.opener.postMessage({ type: "specgap-request", id: id }, "*");
  var tries = 0;
  var timer = setInterval(function () {
    tries += 1;
    readStorage();
    if (window.opener) window.opener.postMessage({ type: "specgap-request", id: id }, "*");
    if (got || tries > 40) {
      clearInterval(timer);
      if (!got) status.textContent = "No snapshot arrived. Close this tab and try again.";
    }
  }, 200);

  clear.addEventListener("click", function () {
    rect = null;
    paint();
  });
  canvas.addEventListener("mousedown", function (event) {
    drag = point(event);
    drag.w = 0;
    drag.h = 0;
  });
  window.addEventListener("mousemove", function (event) {
    if (!drag) return;
    var next = point(event);
    drag.w = next.x - drag.x;
    drag.h = next.y - drag.y;
    paint();
  });
  window.addEventListener("mouseup", function () {
    if (!drag) return;
    if (Math.abs(drag.w) > 4 && Math.abs(drag.h) > 4) rect = box(drag);
    drag = null;
    paint();
  });
  form.addEventListener("submit", function (event) {
    event.preventDefault();
    if (!record) return;
    result.textContent = "Sending…";
    fetch(record.endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        description: form.elements.description.value,
        page_url: record.page_url,
        viewport: record.viewport,
        screenshot: image ? canvas.toDataURL("image/png") : null,
        persona: record.persona,
        context: record.context,
        source: "human",
      }),
    })
      .then(function (response) {
        return response.json().then(function (payload) {
          if (!response.ok) throw new Error(payload.error || "send failed");
          return payload;
        });
      })
      .then(function (payload) {
        result.textContent = "Saved " + payload.feedback_id + ". Run specgap triage.";
      })
      .catch(function (err) {
        result.textContent = err.message;
      });
  });

  function readStorage() {
    try {
      var all = JSON.parse(localStorage.getItem(STORAGE) || "{}");
      if (all[id]) accept(all[id]);
    } catch (err) {}
  }

  function accept(next) {
    if (got || !next || next.id !== id) return;
    if (Date.now() - next.created > 120000) return;
    got = true;
    record = next;
    try {
      var all = JSON.parse(localStorage.getItem(STORAGE) || "{}");
      delete all[id];
      localStorage.setItem(STORAGE, JSON.stringify(all));
    } catch (err) {}
    page.textContent = next.page_url || "";
    if (!next.screenshot) {
      status.textContent = "No snapshot. The note can still be sent.";
      return;
    }
    status.textContent = "Drag one rectangle around the spot, then write the note.";
    image = new Image();
    image.onload = function () {
      canvas.hidden = false;
      clear.hidden = false;
      canvas.width = image.naturalWidth;
      canvas.height = image.naturalHeight;
      paint();
    };
    image.onerror = function () {
      image = null;
      status.textContent = "No snapshot. The note can still be sent.";
    };
    image.src = next.screenshot;
  }

  function point(event) {
    var bounds = canvas.getBoundingClientRect();
    return {
      x: (event.clientX - bounds.left) * (canvas.width / bounds.width),
      y: (event.clientY - bounds.top) * (canvas.height / bounds.height),
    };
  }

  function box(raw) {
    return {
      x: raw.w < 0 ? raw.x + raw.w : raw.x,
      y: raw.h < 0 ? raw.y + raw.h : raw.y,
      w: Math.abs(raw.w),
      h: Math.abs(raw.h),
    };
  }

  function paint() {
    if (!image) return;
    context.drawImage(image, 0, 0);
    var mark = drag ? box(drag) : rect;
    if (!mark) return;
    context.strokeStyle = "#e11d48";
    context.lineWidth = 3;
    context.strokeRect(mark.x, mark.y, mark.w, mark.h);
  }
}
