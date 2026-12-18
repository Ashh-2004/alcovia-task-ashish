const examples = {
  list_students: { role: "parent", caller_id: "P001", args: {} },
  get_roadmap: { role: "teen", caller_id: "ST001", args: { student_id: "ST001" } },
  list_sessions: { role: "teen", caller_id: "ST001", args: { student_id: "ST001", status: "upcoming" } },
  get_progress: { role: "parent", caller_id: "P012", args: { student_id: "ST012", from: "2026-11-01", to: "2026-12-21" } },
  search_faqs: { role: "teen", caller_id: "ST004", args: { query: "how long is a mentor session" } },
  reschedule_session: { role: "parent", caller_id: "P014", args: { session_id: "S005", new_datetime: "2026-12-28T17:30:00+05:30" } },
  escalate_to_coach: { role: "parent", caller_id: "P009", args: { student_id: "ST009", reason: "mentor_change", summary: "Parent asked to discuss a mentor change." } },
  log_feedback: { role: "teen", caller_id: "ST010", args: { student_id: "ST010", text: "The last workshop was too fast." } }
};

const toolSelect = document.querySelector("#tool");
const roleSelect = document.querySelector("#role");
const callerInput = document.querySelector("#caller-id");
const argsContainer = document.querySelector("#arguments");
const description = document.querySelector("#tool-description");
const runButton = document.querySelector("#run-button");
const resetButton = document.querySelector("#reset-button");
const responseBody = document.querySelector("#response-body");
const responseSummary = document.querySelector("#response-summary");
const httpStatus = document.querySelector("#http-status");
const connection = document.querySelector("#connection");
let tools = [];

function showResponse(status, payload, summary) {
  responseSummary.textContent = summary;
  httpStatus.textContent = status ? `${status} · ${status < 400 ? "OK" : "Error"}` : "No response";
  httpStatus.className = `status-badge ${status && status < 400 ? "success" : "failure"}`;
  responseBody.textContent = typeof payload === "string"
    ? payload
    : JSON.stringify(payload, null, 2);
}

function applyExample(toolName) {
  const example = examples[toolName];
  if (!example) return;
  roleSelect.value = example.role;
  callerInput.value = example.caller_id;
  for (const [name, value] of Object.entries(example.args)) {
    const input = argsContainer.querySelector(`[name="${CSS.escape(name)}"]`);
    if (input) input.value = value;
  }
}

function renderArguments(tool) {
  argsContainer.replaceChildren();
  description.textContent = tool.description;
  const properties = tool.parameters.properties || {};
  const required = new Set(tool.parameters.required || []);

  for (const [name, schema] of Object.entries(properties)) {
    const wrapper = document.createElement("div");
    wrapper.className = "argument";
    if (name === "summary" || name === "text" || schema.format === "date-time") {
      wrapper.classList.add("full");
    }

    const label = document.createElement("label");
    label.className = "argument-label";
    label.htmlFor = `arg-${name}`;
    label.textContent = name;
    if (required.has(name)) {
      const requiredLabel = document.createElement("span");
      requiredLabel.className = "required";
      requiredLabel.textContent = " · required";
      label.append(requiredLabel);
    } else {
      const optionalLabel = document.createElement("span");
      optionalLabel.textContent = " · optional";
      label.append(optionalLabel);
    }

    let input;
    if (Array.isArray(schema.enum)) {
      input = document.createElement("select");
      for (const value of schema.enum) {
        const option = document.createElement("option");
        option.value = value;
        option.textContent = value;
        input.append(option);
      }
    } else {
      input = document.createElement("input");
      input.type = schema.format === "date" ? "date" : "text";
      if (schema.format === "date-time") {
        input.placeholder = "2026-12-28T17:30:00+05:30";
      }
    }
    input.id = `arg-${name}`;
    input.name = name;
    input.autocomplete = "off";
    input.required = required.has(name);
    if (name === "summary" || name === "text") input.placeholder = "Enter text";
    wrapper.append(label, input);
    argsContainer.append(wrapper);
  }

  applyExample(tool.name);
}

async function loadTools() {
  try {
    const response = await fetch("/tools");
    if (!response.ok) throw new Error(`Service returned HTTP ${response.status}`);
    const result = await response.json();
    tools = result.tools;
    toolSelect.replaceChildren();
    for (const tool of tools) {
      const option = document.createElement("option");
      option.value = tool.name;
      option.textContent = tool.name;
      toolSelect.append(option);
    }
    connection.textContent = `API connected · ${window.location.host}`;
    connection.className = "connection ready";
    runButton.disabled = false;
    renderArguments(tools[0]);
  } catch (error) {
    connection.textContent = "API unavailable · start python app.py";
    connection.className = "connection error";
    showResponse(null, error.message, "Could not load the tool list.");
  }
}

toolSelect.addEventListener("change", () => {
  const tool = tools.find(item => item.name === toolSelect.value);
  if (tool) renderArguments(tool);
});

document.querySelector("#request-form").addEventListener("submit", async event => {
  event.preventDefault();
  const tool = tools.find(item => item.name === toolSelect.value);
  if (!tool) return;

  const args = {};
  for (const [name] of Object.entries(tool.parameters.properties || {})) {
    const input = argsContainer.querySelector(`[name="${CSS.escape(name)}"]`);
    if (input && input.value.trim() !== "") args[name] = input.value.trim();
  }

  runButton.disabled = true;
  runButton.textContent = "Running...";
  httpStatus.textContent = "Sending";
  httpStatus.className = "status-badge";
  responseSummary.textContent = `POST /tools/${tool.name}`;
  responseBody.textContent = "Waiting for the local API...";

  try {
    const response = await fetch(`/tools/${encodeURIComponent(tool.name)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        caller_id: callerInput.value.trim(),
        role: roleSelect.value,
        args
      })
    });
    const payload = await response.json();
    showResponse(response.status, payload, `POST /tools/${tool.name}`);
  } catch (error) {
    showResponse(null, error.message, "Could not reach the local API.");
  } finally {
    runButton.disabled = false;
    runButton.textContent = "Run tool";
  }
});

resetButton.addEventListener("click", async () => {
  if (!window.confirm("Restore the original synthetic data and clear the local action log?")) return;
  resetButton.disabled = true;
  try {
    const response = await fetch("/reset", { method: "POST" });
    const payload = await response.json();
    showResponse(response.status, payload, "POST /reset");
  } catch (error) {
    showResponse(null, error.message, "Could not reset the local data.");
  } finally {
    resetButton.disabled = false;
  }
});

loadTools();
