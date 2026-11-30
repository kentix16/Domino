const $ = s => document.querySelector(s);
let state = null;
let username = null;
let authMode = "login";
let lobbyMode = "home";

/* ---------- Constantes de layout ---------- */
const TILE_LONG  = 112;
const TILE_SHORT = 56;
const PADDING    = 20;
const GRID_COLUMNS = 8;
const GRID_ROWS = 4;

/* ---------- API ---------- */

async function postJson(url, body) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Erreur de connexion");
  return data;
}

function showError(error) {
  $("#status").textContent = error.message;
}

function setAuthMode(mode) {
  authMode = mode;
  const registering = mode === "register";
  $("#auth-title").textContent = registering ? "Créer un compte" : "Connexion";
  $("#auth-submit").textContent = registering ? "Créer mon compte" : "Se connecter";
  $("#auth-switch-label").textContent = registering
    ? "Tu as déjà un compte ?"
    : "Pas encore de compte ?";
  $("#auth-switch-btn").textContent = registering
    ? "Se connecter"
    : "Créer un compte";
  $("#password-input").autocomplete = registering ? "new-password" : "current-password";
}

async function submitAuth(event) {
  event.preventDefault();
  const endpoint = authMode === "register" ? "/api/register" : "/api/login";
  try {
    const result = await postJson(endpoint, {
      username: $("#username-input").value,
      password: $("#password-input").value,
    });
    username = result.username;
    $("#password-input").value = "";
    lobbyMode = "home";
    $("#status").textContent = "";
    await restoreRoom();
  } catch (error) {
    showError(error);
  }
}

async function restoreRoom() {
  const response = await fetch("/api/state");
  if (response.status === 204) {
    state = null;
  } else if (response.ok) {
    state = await response.json();
  } else {
    throw new Error("Impossible de restaurer la partie");
  }
  render();
}

async function createGame() {
  try {
    state = await postJson("/api/new", {});
    render();
  } catch (error) {
    showError(error);
  }
}

async function joinGame(event) {
  event.preventDefault();
  try {
    state = await postJson("/api/join", {
      room_code: $("#code-input").value,
    });
    render();
  } catch (error) {
    showError(error);
  }
}

async function refreshState() {
  if (!state) return;
  try {
    const response = await fetch("/api/state");
    if (response.status === 204) {
      state = null;
      render();
      return;
    }
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Erreur de connexion");
    state = data;
    render();
  } catch (error) {
    showError(error);
  }
}

async function leaveRoom() {
  try {
    await postJson("/api/leave", {});
    state = null;
    lobbyMode = "home";
    $("#status").textContent = "";
    render();
  } catch (error) {
    showError(error);
  }
}

async function logout() {
  try {
    await postJson("/api/logout", {});
    state = null;
    username = null;
    render();
  } catch (error) {
    showError(error);
  }
}

function showJoinForm() {
  lobbyMode = "join";
  $("#status").textContent = "";
  render();
  $("#code-input").focus();
}

function showLobbyMenu() {
  lobbyMode = "home";
  $("#status").textContent = "";
  render();
}

async function play(a, b, side) {
  try {
    state = await postJson("/api/play", { a, b, side });
    render();
  } catch (error) {
    showError(error);
    await refreshState();
  }
}

async function pass() {
  try {
    state = await postJson("/api/pass", {});
    render();
  } catch (error) {
    showError(error);
    await refreshState();
  }
}

/* ---------- Rendu des tuiles ---------- */

const PIP_POSITIONS = {
  0: [],
  1: [[2, 2]],
  2: [[1, 1], [3, 3]],
  3: [[1, 1], [2, 2], [3, 3]],
  4: [[1, 1], [1, 3], [3, 1], [3, 3]],
  5: [[1, 1], [1, 3], [2, 2], [3, 1], [3, 3]],
  6: [[1, 1], [1, 3], [2, 1], [2, 3], [3, 1], [3, 3]],
};

function renderHalf(value) {
  const positions = PIP_POSITIONS[value] ?? [];
  const cells = [];
  for (let r = 1; r <= 3; r++) {
    for (let c = 1; c <= 3; c++) {
      const hasPip = positions.some(([rr, cc]) => rr === r && cc === c);
      cells.push(hasPip ? '<div class="pip"></div>' : "<div></div>");
    }
  }
  return `<div class="half">${cells.join("")}</div>`;
}

/* ---------- Plateau serpentin ---------- */

function placeTiles(boardData) {
  const container = $("#board");
  container.innerHTML = "";
  computeLayout(boardData, container.clientWidth).forEach(t => {
    const el = document.createElement("div");
    el.className = "tile placed";
    if (t.a === t.b) el.classList.add("double");
    if (t.horizontal) el.classList.add("horizontal");

    const w = t.horizontal ? TILE_LONG : TILE_SHORT;
    const h = t.horizontal ? TILE_SHORT : TILE_LONG;

    el.style.left   = t.x + "px";
    el.style.top    = t.y + "px";
    el.style.width  = w + "px";
    el.style.height = h + "px";

    el.innerHTML = renderHalf(t.a) + renderHalf(t.b);
    container.appendChild(el);
  });
}

/* ---------- Clic sur une tuile de la main ---------- */

function handleTileClick(a, b) {
  if (!state || !state.my_turn || state.finished) return;

  if (state.left_end === null) return play(a, b, "right");

  const canL = a === state.left_end || b === state.left_end;
  const canR = a === state.right_end || b === state.right_end;

  if (canL && !canR) return play(a, b, "left");
  if (canR && !canL) return play(a, b, "right");
  if (canL && canR) {
    const side = confirm("Poser à GAUCHE ? (OK = gauche, Annuler = droite)")
      ? "left"
      : "right";
    return play(a, b, side);
  }
  alert("Domino non jouable");
}

/* ---------- Rendu global ---------- */

function render() {
  const authenticated = Boolean(username);
  $("#auth-panel").hidden = authenticated;
  $("#account-bar").hidden = !authenticated;
  $("#account-name").textContent = username || "";
  $("#welcome-name").textContent = username || "";
  $("#lobby").hidden = !authenticated || Boolean(state);
  $("#lobby-menu").hidden = lobbyMode !== "home";
  $("#join-form").hidden = lobbyMode !== "join";
  $("#room-info").hidden = !authenticated || !state;
  $("#game-panel").hidden = !authenticated || !state || !state.started;

  if (!authenticated) {
    $("#status").textContent = "Connecte-toi ou crée un compte";
    return;
  }
  if (!state) {
    if (!$("#status").textContent) {
      $("#status").textContent = "Choisis une action dans le menu";
    }
    return;
  }

  $("#room-code").textContent = state.room_code;
  $("#leave-room-btn").textContent = state.started
    ? "Quitter la partie"
    : "Annuler et revenir au menu";
  $("#leave-room-btn").disabled = state.started && !state.finished;
  $("#waiting-players").replaceChildren();
  state.players.forEach(player => {
    const item = document.createElement("div");
    item.className = "opp";
    item.textContent = `${player.is_me ? "👤 Toi" : "👤"} — ${player.name}`;
    $("#waiting-players").appendChild(item);
  });
  $("#waiting-message").textContent = state.started
    ? "La partie a commencé."
    : `En attente des joueurs (${state.players.length}/${state.required_players})…`;

  if (!state.started) {
    $("#status").textContent = "En attente des joueurs";
    return;
  }

  const winner = state.players.find(player => player.name === state.winner);
  $("#match-score").textContent = state.finished
    ? `Partie terminée — objectif : ${state.score_target} points`
    : `Manche ${state.round_number} — premier à ${state.score_target} points`;
  $("#scoreboard").replaceChildren();
  state.players.forEach(player => {
    const item = document.createElement("div");
    item.className = `score-card ${player.is_current ? "current" : ""}`;
    const name = document.createElement("span");
    name.textContent = player.is_me ? `Toi — ${player.name}` : player.name;
    const score = document.createElement("strong");
    score.textContent = `${player.score} / ${state.score_target}`;
    item.append(name, score);
    $("#scoreboard").appendChild(item);
  });

  if (state.last_round) {
    const lastRound = state.last_round;
    if (lastRound.tied) {
      $("#round-message").textContent =
        `Manche ${lastRound.number} bloquée à égalité : aucun point marqué.`;
    } else {
      const roundResult = lastRound.blocked
        ? `${lastRound.winner} gagne la manche bloquée avec le moins de points en main`
        : `${lastRound.winner} gagne la manche`;
      $("#round-message").textContent =
        `${roundResult} et marque ${lastRound.points} points.`;
    }
  } else {
    $("#round-message").textContent = "";
  }

  $("#status").textContent = state.finished
    ? `🏆 ${state.winner} gagne avec ${winner ? winner.score : 0} points`
    : state.my_turn
    ? "À toi de jouer"
    : "En attente du joueur suivant…";

  $("#opponents").replaceChildren();
  state.players.filter(player => !player.is_me).forEach(player => {
    const item = document.createElement("div");
    item.className = `opp ${player.is_current ? "current" : ""}`;
    item.textContent = `👤 ${player.name} — ${player.count} tuiles`;
    $("#opponents").appendChild(item);
  });

  placeTiles(state.board);

  // main
  $("#hand").innerHTML = state.hand
    .map(
      t => `
      <div class="tile-wrap" data-a="${t.a}" data-b="${t.b}">
        ${renderTile(t, "clickable")}
      </div>`
    )
    .join("");

  document.querySelectorAll(".tile-wrap").forEach(wrap => {
    wrap.querySelector(".tile").onclick = () =>
      handleTileClick(+wrap.dataset.a, +wrap.dataset.b);
  });

  $("#pass-btn").disabled = !state.my_turn || state.finished;
}

/* ---------- Rendu d'une tuile (main) ---------- */

function renderTile(t, extra = "", horizontal = false) {
  const isDouble = t.a === t.b;
  return `
    <div class="tile ${horizontal ? "horizontal" : ""} ${isDouble ? "double" : ""} ${extra}">
      ${renderHalf(t.a)}
      ${renderHalf(t.b)}
    </div>`;
}
function computeLayout(board, containerWidth) {
  const result = [];
  const gridWidth = GRID_COLUMNS * TILE_LONG;
  const startX = Math.max(PADDING, (containerWidth - gridWidth) / 2);
  const path = [];

  for (let column = 0; column < GRID_COLUMNS; column++) {
    path.push({ row: 0, column });
  }
  for (let row = 1; row < GRID_ROWS; row++) {
    path.push({ row, column: GRID_COLUMNS - 1 });
  }
  for (let column = GRID_COLUMNS - 2; column >= 0; column--) {
    path.push({ row: GRID_ROWS - 1, column });
  }
  for (let row = GRID_ROWS - 2; row >= 1; row--) {
    path.push({ row, column: 0 });
  }

  let top = 1;
  let bottom = GRID_ROWS - 2;
  let left = 1;
  let right = GRID_COLUMNS - 2;

  while (top <= bottom && left <= right) {
    for (let column = left; column <= right; column++) {
      path.push({ row: top, column });
    }
    top += 1;

    for (let row = top; row <= bottom; row++) {
      path.push({ row, column: right });
    }
    right -= 1;

    if (top <= bottom) {
      for (let column = right; column >= left; column--) {
        path.push({ row: bottom, column });
      }
      bottom -= 1;
    }

    if (left <= right) {
      for (let row = bottom; row >= top; row--) {
        path.push({ row, column: left });
      }
      left += 1;
    }
  }

  board.slice(0, path.length).forEach((tile, index) => {
    const { row, column } = path[index];
    const previous = path[index - 1];
    const from = previous ?? { row, column: column - 1 };
    const horizontal = from.row === row;
    const reversed = horizontal
      ? column < from.column
      : row < from.row;
    const isDouble = tile.a === tile.b;
    const slotX = startX + column * TILE_LONG;
    const slotY = PADDING + row * TILE_LONG;

    result.push({
      a: reversed ? tile.b : tile.a,
      b: reversed ? tile.a : tile.b,
      x: slotX + (horizontal
        ? (isDouble ? (TILE_LONG - TILE_SHORT) / 2 : 0)
        : (isDouble ? 0 : (TILE_LONG - TILE_SHORT) / 2)),
      y: slotY + (horizontal
        ? (isDouble ? 0 : (TILE_LONG - TILE_SHORT) / 2)
        : (isDouble ? (TILE_LONG - TILE_SHORT) / 2 : 0)),
      horizontal: horizontal ? !isDouble : isDouble,
    });
  });

  return result;
}

/* ---------- Init ---------- */

window.addEventListener("resize", () => {
  if (state && state.started) placeTiles(state.board);
});

$("#auth-form").addEventListener("submit", submitAuth);
$("#auth-switch-btn").onclick = () =>
  setAuthMode(authMode === "login" ? "register" : "login");
$("#create-btn").onclick = createGame;
$("#show-join-btn").onclick = showJoinForm;
$("#join-form").addEventListener("submit", joinGame);
$("#back-btn").onclick = showLobbyMenu;
$("#leave-room-btn").onclick = leaveRoom;
$("#logout-btn").onclick = logout;
$("#pass-btn").onclick = pass;

async function restoreSession() {
  const response = await fetch("/api/auth");
  if (!response.ok) throw new Error("Impossible de vérifier la session");
  const auth = await response.json();
  username = auth.authenticated ? auth.username : null;
  if (username) await restoreRoom();
  else render();
}

setAuthMode("login");
restoreSession().catch(showError);
window.setInterval(refreshState, 1000);