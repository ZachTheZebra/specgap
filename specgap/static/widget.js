(function () {
  var script = document.currentScript;
  var endpoint = (script && script.dataset.endpoint) || "/feedback";

  var button = document.createElement("button");
  button.type = "button";
  button.textContent = "Feedback";
  button.style.cssText =
    "position:fixed;right:16px;bottom:16px;z-index:9999;padding:8px 12px";

  var panel = document.createElement("form");
  panel.style.cssText = [
    "display:none",
    "position:fixed",
    "right:16px",
    "bottom:64px",
    "width:320px",
    "padding:12px",
    "background:#fff",
    "color:#111",
    "border:1px solid #ccc",
    "z-index:9999",
    "font:14px sans-serif",
  ].join(";");
  panel.innerHTML = [
    '<label>What happened?<br><textarea name="description" required rows="4" style="width:100%"></textarea></label>',
    '<label>Page URL<br><input name="page_url" style="width:100%"></label>',
    '<label>Persona<br><input name="persona" style="width:100%"></label>',
    '<label>Context<br><input name="context" placeholder="feature flag, component" style="width:100%"></label>',
    '<label>Source<br><select name="source"><option value="human">human</option><option value="agent">agent</option></select></label>',
    '<label>Agent id<br><input name="agent_id" placeholder="accessibility-persona" style="width:100%"></label>',
    '<label>Probe type<br><input name="probe_type" placeholder="sweep, visual" style="width:100%"></label>',
    '<label>Confidence<br><input name="confidence" type="number" min="0" max="1" step="0.01" style="width:100%"></label>',
    '<label>Screenshot<br><input name="screenshot" type="file" accept="image/*"></label>',
    '<button type="submit">Send</button>',
    '<pre class="result" style="white-space:pre-wrap"></pre>',
  ].join("");

  panel.elements.page_url.value = location.href;
  button.addEventListener("click", function () {
    panel.style.display = panel.style.display === "none" ? "block" : "none";
  });
  panel.addEventListener("submit", function (event) {
    event.preventDefault();
    var file = panel.elements.screenshot.files[0];
    var send = function (screenshot) {
      var body = {
        description: panel.elements.description.value,
        page_url: panel.elements.page_url.value,
        persona: panel.elements.persona.value || null,
        context: panel.elements.context.value || null,
        source: panel.elements.source.value || "human",
        agent_id: panel.elements.agent_id.value || null,
        probe_type: panel.elements.probe_type.value || null,
        confidence: panel.elements.confidence.value === "" ? null : Number(panel.elements.confidence.value),
        viewport: window.innerWidth + "x" + window.innerHeight,
        screenshot: screenshot,
      };
      fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      })
        .then(function (response) {
          return response.json();
        })
        .then(function (payload) {
          var handoff = payload.handoff || {};
          panel.querySelector(".result").textContent = [
            handoff.classification || payload.error || "error",
            handoff.winning_spec_id || "",
            handoff.routed_to || "",
            handoff.score != null ? String(handoff.score) : "",
          ].join("\n");
        });
    };
    if (!file) {
      send(null);
      return;
    }
    var reader = new FileReader();
    reader.onload = function () {
      send(reader.result);
    };
    reader.readAsDataURL(file);
  });

  document.body.appendChild(panel);
  document.body.appendChild(button);
})();
