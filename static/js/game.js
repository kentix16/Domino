const $ = s => document.querySelector(s);
let state = null;
let username = null;
let authMode = "login";
let lobbyMode = "home";
let pendingTile = null;
let lastMoveSequence = 0;
let remoteMoveQueue = [];
let animatingRemoteMove = false;
let refreshInProgress = false;
let lastAnimatedRound = 0;
let celebrationTimeout = null;
let turnNotificationTimeout = null;
let lastNotifiedTurnKey = null;
let historyEntries = [];
let voiceRoomCode = null;
let voicePlayerId = null;
let voiceSignalCursor = 0;
let voiceGeneration = 0;
let voiceLocalStream = null;
let voiceToggleInProgress = false;
let voiceStatusError = null;
let voicePeers = new Map();
let voiceOfferStarted = new Set();
let voicePendingCandidates = new Map();
let voiceRemoteStreams = new Map();
let voiceAudioElements = new Map();

/* ---------- Constantes de layout ---------- */
const TILE_LONG  = 112;
const TILE_SHORT = 56;
const PADDING    = 20;
const BOARD_LEFT_SHIFT = 16;
const DOUBLE_SIDE_COMPRESSION = 16;
const MIN_BOARD_ZOOM = 0.2;
const MAX_BOARD_ZOOM = 2;
const BOARD_ZOOM_STEP = 0.2;
const GRID_COLUMNS = 8;
const GRID_ROWS = 4;
let boardZoom = 1;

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

function setVoiceStatus(message, isError = false) {
  voiceStatusError = isError ? message : null;
  const status = $("#voice-status");
  status.textContent = message;
  status.classList.toggle("voice-error", isError);
}

function updateVoiceStatus() {
  const enabled = Boolean(
    voiceLocalStream &&
    voiceLocalStream.getAudioTracks().some(track => track.readyState === "live")
  );
  const button = $("#voice-toggle-btn");
  button.textContent = enabled ? "Couper mon micro" : "Activer mon micro";
  button.setAttribute("aria-pressed", String(enabled));
  button.disabled =
    voiceToggleInProgress || typeof RTCPeerConnection === "undefined";

  const connections = [...voicePeers.values()].map(peer => peer.connectionState);
  const connectedCount = connections.filter(status => status === "connected").length;
  const failed = connections.includes("failed");
  const suffix = failed
    ? " — Connexion audio impossible avec un joueur."
    : connections.length && connectedCount < connections.length
    ? " — Connexion aux autres joueurs en cours…"
    : connections.length
    ? " — Connecté aux autres joueurs."
    : "";
  const message = voiceStatusError
    ? `${voiceStatusError}${suffix}`
    : `${enabled ? "Micro activé" : "Micro désactivé"}${suffix}`;
  const status = $("#voice-status");
  status.textContent = message;
  status.classList.toggle("voice-error", Boolean(voiceStatusError));
}

function closeVoiceConnections() {
  voiceGeneration += 1;
  voicePeers.forEach(peer => peer.close());
  voicePeers.clear();
  voiceOfferStarted.clear();
  voicePendingCandidates.clear();
  voiceRemoteStreams.clear();
  voiceAudioElements.clear();
  $("#voice-audio").replaceChildren();
  $("#voice-listen-btn").hidden = true;
  $("#voice-listen-status").textContent = "";
  if (voiceLocalStream) {
    voiceLocalStream.getTracks().forEach(track => track.stop());
    voiceLocalStream = null;
  }
  voiceSignalCursor = 0;
  voiceStatusError = null;
  updateVoiceStatus();
}

function showPlaybackBlocked() {
  $("#voice-listen-btn").hidden = false;
  $("#voice-listen-status").textContent =
    "Le navigateur bloque le son reçu. Clique sur « Activer l’écoute » pour l’autoriser.";
}

function playRemoteAudio(audio) {
  audio.play().then(() => {
    if ([...voiceAudioElements.values()].every(element => !element.paused)) {
      $("#voice-listen-btn").hidden = true;
      $("#voice-listen-status").textContent = "";
    }
  }).catch(showPlaybackBlocked);
}

function enableVoicePlayback() {
  const audioElements = [...voiceAudioElements.values()];
  if (!audioElements.length) {
    $("#voice-listen-status").textContent =
      "Aucun son reçu pour le moment. Vérifie que les autres joueurs ont activé leur micro.";
    return;
  }
  Promise.all(audioElements.map(audio => audio.play()))
    .then(() => {
      $("#voice-listen-btn").hidden = true;
      $("#voice-listen-status").textContent = "";
    })
    .catch(showPlaybackBlocked);
}

function resetVoiceConnections() {
  closeVoiceConnections();
  voiceRoomCode = null;
  voicePlayerId = null;
}

function audioSender(peerConnection) {
  const transceiver = peerConnection
    .getTransceivers()
    .find(item => item.receiver.track.kind === "audio");
  return transceiver ? transceiver.sender : null;
}

async function replaceLocalAudioTrack(peerConnection, track) {
  const sender = audioSender(peerConnection);
  if (!sender) throw new Error("Piste audio WebRTC introuvable");
  await sender.replaceTrack(track);
}

async function attachLocalAudioTrack(peerConnection) {
  const track = voiceLocalStream
    ? voiceLocalStream.getAudioTracks()[0] || null
    : null;
  await replaceLocalAudioTrack(peerConnection, track);
}

async function sendVoiceSignal(toPlayerId, type, data) {
  await postJson("/api/voice/signal", {
    to_player_id: toPlayerId,
    type,
    data,
  });
}

function ensureVoicePeer(player) {
  const existing = voicePeers.get(player.player_key);
  if (existing) return existing;

  const peerConnection = new RTCPeerConnection({
    iceServers: [{ urls: "stun:stun.l.google.com:19302" }],
  });
  peerConnection.addTransceiver("audio", { direction: "sendrecv" });
  voicePeers.set(player.player_key, peerConnection);
  const peerRoomCode = voiceRoomCode;

  peerConnection.onicecandidate = event => {
    if (
      !event.candidate ||
      voiceRoomCode !== peerRoomCode ||
      voicePeers.get(player.player_key) !== peerConnection
    ) return;
    sendVoiceSignal(
      player.player_key,
      "candidate",
      event.candidate.toJSON(),
    ).catch(error => setVoiceStatus(error.message, true));
  };
  peerConnection.ontrack = event => {
    const stream = event.streams[0] || new MediaStream([event.track]);
    voiceRemoteStreams.set(player.player_key, stream);
    let audio = voiceAudioElements.get(player.player_key);
    if (!audio) {
      audio = document.createElement("audio");
      audio.autoplay = true;
      audio.playsInline = true;
      audio.volume = 1;
      audio.setAttribute("aria-label", `Voix de ${player.name}`);
      $("#voice-audio").appendChild(audio);
      voiceAudioElements.set(player.player_key, audio);
    }
    audio.srcObject = stream;
    playRemoteAudio(audio);
  };
  peerConnection.onconnectionstatechange = updateVoiceStatus;
  return peerConnection;
}

async function startVoiceOffer(player, peerConnection) {
  const roomCode = voiceRoomCode;
  await attachLocalAudioTrack(peerConnection);
  const offer = await peerConnection.createOffer();
  await peerConnection.setLocalDescription(offer);
  if (
    voiceRoomCode !== roomCode ||
    voicePeers.get(player.player_key) !== peerConnection
  ) return;
  const description = peerConnection.localDescription;
  await sendVoiceSignal(
    player.player_key,
    "offer",
    { type: description.type, sdp: description.sdp },
  );
}

function syncVoiceConnections(currentState) {
  if (!currentState || !currentState.started) {
    if (voiceRoomCode && (!currentState || currentState.room_code !== voiceRoomCode)) {
      resetVoiceConnections();
    }
    return;
  }

  const me = currentState.players.find(player => player.is_me);
  if (!me || !me.player_key) return;
  if (
    voiceRoomCode !== currentState.room_code ||
    (voicePlayerId && voicePlayerId !== me.player_key)
  ) {
    closeVoiceConnections();
    voiceRoomCode = currentState.room_code;
  }
  voiceRoomCode = currentState.room_code;
  voicePlayerId = me.player_key;

  if (typeof RTCPeerConnection === "undefined") {
    setVoiceStatus("Ce navigateur ne prend pas en charge WebRTC.", true);
    return;
  }
  try {
    currentState.players
      .filter(player => !player.is_me && player.player_key)
      .forEach(player => {
        const peerConnection = ensureVoicePeer(player);
        if (voicePlayerId < player.player_key && !voiceOfferStarted.has(player.player_key)) {
          voiceOfferStarted.add(player.player_key);
          startVoiceOffer(player, peerConnection).catch(error => {
            setVoiceStatus(error.message, true);
          });
        }
      });
  } catch (error) {
    setVoiceStatus(error.message, true);
  }
  updateVoiceStatus();
}

async function flushVoiceCandidates(playerId, peerConnection) {
  const candidates = voicePendingCandidates.get(playerId) || [];
  voicePendingCandidates.delete(playerId);
  for (const candidate of candidates) {
    await peerConnection.addIceCandidate(candidate);
  }
}

async function handleVoiceSignal(signal) {
  const player = state && state.players.find(
    current => current.player_key === signal.from_player_id,
  );
  if (!player) return;
  const peerConnection = ensureVoicePeer(player);

  if (signal.type === "candidate") {
    if (!peerConnection.remoteDescription) {
      const pending = voicePendingCandidates.get(player.player_key) || [];
      pending.push(signal.data);
      voicePendingCandidates.set(player.player_key, pending);
    } else {
      await peerConnection.addIceCandidate(signal.data);
    }
    return;
  }

  await attachLocalAudioTrack(peerConnection);
  if (
    (signal.type === "offer" && peerConnection.remoteDescription?.type === "offer") ||
    (signal.type === "answer" && peerConnection.remoteDescription?.type === "answer")
  ) return;
  await peerConnection.setRemoteDescription(signal.data);
  await flushVoiceCandidates(player.player_key, peerConnection);
  if (signal.type === "offer") {
    const answer = await peerConnection.createAnswer();
    await peerConnection.setLocalDescription(answer);
    const description = peerConnection.localDescription;
    await sendVoiceSignal(
      player.player_key,
      "answer",
      { type: description.type, sdp: description.sdp },
    );
  }
}

async function processVoiceSignals(data) {
  if (!Array.isArray(data.voice_signals)) return;
  if (typeof RTCPeerConnection === "undefined") {
    if (Number.isInteger(data.voice_sequence)) {
      voiceSignalCursor = Math.max(voiceSignalCursor, data.voice_sequence);
    }
    return;
  }
  for (const signal of data.voice_signals) {
    if (signal.sequence <= voiceSignalCursor) continue;
    await handleVoiceSignal(signal);
  }
  if (Number.isInteger(data.voice_sequence)) {
    voiceSignalCursor = Math.max(voiceSignalCursor, data.voice_sequence);
  }
}

async function processVoiceSignalsSafely(data) {
  try {
    await processVoiceSignals(data);
  } catch (error) {
    setVoiceStatus(error.message, true);
  }
}

async function toggleVoice() {
  if (voiceToggleInProgress) return;
  const generation = voiceGeneration;
  voiceStatusError = null;
  voiceToggleInProgress = true;
  updateVoiceStatus();
  try {
    if (voiceLocalStream) {
      const stream = voiceLocalStream;
      try {
        await Promise.all(
          [...voicePeers.values()].map(peerConnection =>
            replaceLocalAudioTrack(peerConnection, null)
          ),
        );
      } finally {
        stream.getTracks().forEach(track => track.stop());
        voiceLocalStream = null;
      }
    } else {
      if (!window.isSecureContext) {
        throw new Error("Le micro nécessite une connexion HTTPS sécurisée.");
      }
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        throw new Error("Ce navigateur ne permet pas l’accès au micro.");
      }
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: true,
        video: false,
      });
      if (generation !== voiceGeneration) {
        stream.getTracks().forEach(track => track.stop());
        return;
      }
      if (!stream.getAudioTracks().length) {
        stream.getTracks().forEach(track => track.stop());
        throw new Error("Aucun microphone audio n’a été détecté.");
      }
      voiceLocalStream = stream;
      try {
        await Promise.all(
          [...voicePeers.values()].map(attachLocalAudioTrack)
        );
        if (generation !== voiceGeneration) return;
      } catch (error) {
        stream.getTracks().forEach(track => track.stop());
        voiceLocalStream = null;
        throw error;
      }
      for (const audio of voiceAudioElements.values()) {
        playRemoteAudio(audio);
      }
    }
  } catch (error) {
    if (generation === voiceGeneration) {
      setVoiceStatus(error.message, true);
    }
  } finally {
    voiceToggleInProgress = false;
    updateVoiceStatus();
  }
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
    lastNotifiedTurnKey = null;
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
    resetVoiceConnections();
  } else if (response.ok) {
    state = await response.json();
    syncVoiceConnections(state);
    await processVoiceSignalsSafely(state);
  } else {
    throw new Error("Impossible de restaurer la partie");
  }
  lastMoveSequence = state ? state.move_sequence : 0;
  lastAnimatedRound = state && state.last_round
    ? state.last_round.number
    : 0;
  notifyTurnIfNeeded(state);
  render();
}

function showCreateForm() {
  lobbyMode = "create";
  $("#status").textContent = "";
  render();
}

async function createGame(event) {
  event.preventDefault();
  try {
    lastNotifiedTurnKey = null;
    state = await postJson("/api/new", {
      score_target: Number($("#score-target-input").value),
      zero_opponents_target: Number($("#zero-opponents-target-input").value),
      minimum_points_to_activate: Number($("#minimum-points-input").value),
      double_six_direct_win: $("#double-six-input").checked,
      date_points_direct_win: $("#date-points-direct-win-input").checked,
    });
    lastMoveSequence = state.move_sequence || 0;
    lastAnimatedRound = 0;
    remoteMoveQueue = [];
    animatingRemoteMove = false;
    render();
  } catch (error) {
    showError(error);
  }
}

async function joinGame(event) {
  event.preventDefault();
  try {
    lastNotifiedTurnKey = null;
    state = await postJson("/api/join", {
      room_code: $("#code-input").value,
    });
    lastMoveSequence = state.move_sequence || 0;
    lastAnimatedRound = state.last_round ? state.last_round.number : 0;
    remoteMoveQueue = [];
    animatingRemoteMove = false;
    notifyTurnIfNeeded(state);
    render();
  } catch (error) {
    showError(error);
  }
}

async function refreshState() {
  if (!state || refreshInProgress) return;
  refreshInProgress = true;
  try {
    const response = await fetch(
      `/api/state?after_move=${lastMoveSequence}&after_voice=${voiceSignalCursor}`,
    );
    if (response.status === 204) {
      state = null;
      lastNotifiedTurnKey = null;
      resetVoiceConnections();
      render();
      return;
    }
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Erreur de connexion");
    await receiveState(data);
  } catch (error) {
    showError(error);
  } finally {
    refreshInProgress = false;
  }
}

async function receiveState(data) {
  const unseenMoves = (data.moves || []).filter(
    move => move.sequence > lastMoveSequence
  );
  lastMoveSequence = Math.max(lastMoveSequence, data.move_sequence || 0);

  if (state && state.finished && !data.finished) {
    lastAnimatedRound = 0;
  }
  if (!state || data.move_sequence >= state.move_sequence) {
    state = data;
    notifyTurnIfNeeded(state);
  }
  syncVoiceConnections(state);
  await processVoiceSignalsSafely(data);
  if (state.last_round && state.last_round.number > lastAnimatedRound) {
    showRoundCelebration(
      state.last_round,
      state.finished,
      state.minimum_points_to_activate,
    );
    lastAnimatedRound = state.last_round.number;
  }
  render();
  remoteMoveQueue.push(...unseenMoves.filter(move => !move.is_me));
  playNextRemoteMove();
}

function notifyTurnIfNeeded(nextState) {
  if (
    !nextState ||
    !nextState.started ||
    !nextState.my_turn ||
    nextState.finished
  ) {
    return;
  }

  const turnKey =
    `${nextState.room_code}:${nextState.round_number}:${nextState.move_sequence}`;
  if (turnKey === lastNotifiedTurnKey) return;
  lastNotifiedTurnKey = turnKey;
  showTurnNotification();
}

function showTurnNotification() {
  const notification = $("#turn-notification");
  const card = document.createElement("div");
  card.className = "turn-notification-card";
  card.textContent = "🎲 À toi de jouer !";
  notification.replaceChildren(card);
  notification.hidden = false;
  if (turnNotificationTimeout !== null) {
    window.clearTimeout(turnNotificationTimeout);
  }
  turnNotificationTimeout = window.setTimeout(() => {
    notification.hidden = true;
    notification.replaceChildren();
    turnNotificationTimeout = null;
  }, 2300);
}

function showRoundCelebration(round, matchFinished, minimumPointsToActivate) {
  const celebration = $("#round-celebration");
  let message;
  if (round.direct_win_reason === "date_points") {
    message =
      `Victoire directe ! ${round.winner} a marqué ${round.round_points} points, ` +
      `soit le jour ${round.date_points_target} du mois.`;
  } else if (round.direct_win_reason === "double_six") {
    message = `Victoire directe ! ${round.winner} gagne avec le double-six final.`;
  } else if (round.tied) {
    message = `Fin de la manche ${round.number} : égalité.`;
  } else if (round.points_locked) {
    message =
      `${round.winner} gagne la manche, mais n’ajoute pas de points : ` +
      `le seuil de ${minimumPointsToActivate} points n’est pas atteint.`;
  } else if (matchFinished) {
    message = `Partie gagnée ! ${round.winner} remporte la partie.`;
  } else {
    message = `${round.winner} gagne la manche ${round.number} et marque ${round.points} points !`;
  }

  const card = document.createElement("div");
  card.className = "round-celebration-card";
  card.textContent = message;
  celebration.replaceChildren(card);
  celebration.hidden = false;
  if (celebrationTimeout !== null) {
    window.clearTimeout(celebrationTimeout);
  }
  celebrationTimeout = window.setTimeout(() => {
    celebration.hidden = true;
    celebration.replaceChildren();
    celebrationTimeout = null;
  }, 2900);
}

async function respondToReplay(action) {
  try {
    const data = await postJson("/api/replay", { action });
    await receiveState(data);
  } catch (error) {
    showError(error);
    await refreshState();
  }
}

function playNextRemoteMove() {
  if (animatingRemoteMove) return;
  const move = remoteMoveQueue.shift();
  if (!move) {
    if (state && state.started) placeTiles(state.board);
    return;
  }

  animatingRemoteMove = true;
  placeTiles(move.board, move.index);
  window.setTimeout(() => {
    animatingRemoteMove = false;
    playNextRemoteMove();
  }, 550);
}

async function leaveRoom() {
  try {
    await postJson("/api/leave", {});
    resetVoiceConnections();
    state = null;
    lobbyMode = "home";
    lastNotifiedTurnKey = null;
    $("#status").textContent = "";
    render();
  } catch (error) {
    showError(error);
  }
}

async function logout() {
  try {
    await postJson("/api/logout", {});
    resetVoiceConnections();
    state = null;
    username = null;
    lastNotifiedTurnKey = null;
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

async function showHistory() {
  try {
    const response = await fetch("/api/history");
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Impossible de charger l’historique");
    historyEntries = data.matches;
    lobbyMode = "history";
    $("#status").textContent = "";
    render();
  } catch (error) {
    showError(error);
  }
}

function renderHistory() {
  const list = $("#history-list");
  list.replaceChildren();
  if (!historyEntries.length) {
    const empty = document.createElement("li");
    empty.textContent = "Aucune partie terminée pour le moment.";
    list.appendChild(empty);
    return;
  }

  historyEntries.forEach(match => {
    const item = document.createElement("li");
    const result = document.createElement("strong");
    result.textContent = match.result === "won" ? "Gagné" : "Perdu";
    const details = document.createElement("span");
    details.textContent =
      `Le ${match.played_at} — Adversaires : ${match.opponents.join(", ")}` +
      ` — Vainqueur : ${match.winner_name}`;
    item.append(result, details);
    list.appendChild(item);
  });
}

function showLobbyMenu() {
  lobbyMode = "home";
  $("#status").textContent = "";
  render();
}

async function play(a, b, side) {
  try {
    const data = await postJson("/api/play", {
      a, b, side, after_move: lastMoveSequence,
    });
    pendingTile = null;
    await receiveState(data);
  } catch (error) {
    showError(error);
    await refreshState();
  }
}

async function pass() {
  try {
    const data = await postJson("/api/pass", { after_move: lastMoveSequence });
    await receiveState(data);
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

function placeTiles(boardData, animatedIndex = null) {
  const container = $("#board");
  const content = $("#board-content");
  const layoutWidth = container.clientWidth;
  content.replaceChildren();
  content.style.width = `${layoutWidth}px`;
  content.style.height = `${container.clientHeight}px`;
  const offsetX = Math.max(0, (container.clientWidth * (1 - boardZoom)) / 2);
  const offsetY = Math.max(0, (container.clientHeight * (1 - boardZoom)) / 2);
  content.style.transform =
    `translate(${offsetX}px, ${offsetY}px) scale(${boardZoom})`;
  computeLayout(boardData, layoutWidth).forEach((t, index) => {
    const el = document.createElement("div");
    el.className = "tile placed";
    if (index === animatedIndex) el.classList.add("tile-entering");
    if (t.a === t.b) el.classList.add("double");
    if (t.horizontal) el.classList.add("horizontal");

    const w = t.horizontal ? TILE_LONG : TILE_SHORT;
    const h = t.horizontal ? TILE_SHORT : TILE_LONG;

    el.style.left   = t.x + "px";
    el.style.top    = t.y + "px";
    el.style.width  = w + "px";
    el.style.height = h + "px";

    el.innerHTML = renderHalf(t.a) + renderHalf(t.b);
    content.appendChild(el);
  });
}

function setBoardZoom(value) {
  boardZoom = Math.round(
    Math.min(MAX_BOARD_ZOOM, Math.max(MIN_BOARD_ZOOM, value)) * 10
  ) / 10;
  $("#board-zoom-value").textContent = `${Math.round(boardZoom * 100)} %`;
  $("#zoom-out-btn").disabled = boardZoom <= MIN_BOARD_ZOOM;
  $("#zoom-in-btn").disabled = boardZoom >= MAX_BOARD_ZOOM;
  if (state && state.started) placeTiles(state.board);
}

/* ---------- Clic sur une tuile de la main ---------- */

function handleTileClick(a, b) {
  if (!state || !state.my_turn || state.finished) return;

  if (state.left_end === null) {
    if (
      state.opening_tile &&
      (state.opening_tile.a !== a || state.opening_tile.b !== b)
    ) {
      $("#status").textContent = "Tu dois commencer avec le plus petit double";
      return;
    }
    return play(a, b, "right");
  }

  const canL = a === state.left_end || b === state.left_end;
  const canR = a === state.right_end || b === state.right_end;

  if (canL && !canR) return play(a, b, "left");
  if (canR && !canL) return play(a, b, "right");
  if (canL && canR) {
    pendingTile = { a, b };
    $("#status").textContent = "Choisis l’extrémité du plateau où poser le domino";
    render();
    return;
  }
  pendingTile = null;
  alert("Domino non jouable");
}

function placePendingTile(side) {
  if (!pendingTile) return;
  play(pendingTile.a, pendingTile.b, side);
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
  $("#create-form").hidden = lobbyMode !== "create";
  $("#join-form").hidden = lobbyMode !== "join";
  $("#history-panel").hidden = lobbyMode !== "history";
  $("#room-info").hidden = !authenticated || !state;
  $("#game-panel").hidden = !authenticated || !state || !state.started;
  $("#voice-controls").hidden = !state || !state.started;

  if (!authenticated) {
    $("#status").textContent = "Connecte-toi ou crée un compte";
    return;
  }
  if (!state) {
    if (lobbyMode === "history") renderHistory();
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
  const scoreActivationRule = state.minimum_points_to_activate
    ? `Le score d’un joueur s’active après une manche gagnée avec au moins ${state.minimum_points_to_activate} points.`
    : "Le score est actif dès la première manche.";
  $("#room-rules").textContent =
    `Objectifs : ${state.score_target} points, ou ${state.zero_opponents_target} ` +
    `si les deux adversaires ont encore 0 point. ${scoreActivationRule} ` +
    `Victoire directe au double-six : ${state.double_six_direct_win ? "activée" : "désactivée"}. ` +
    `Victoire directe si une manche rapporte ${state.date_points_target} points : ` +
    `${state.date_points_direct_win ? "activée" : "désactivée"}.`;

  if (!state.started) {
    $("#status").textContent = "En attente des joueurs";
    return;
  }
  if (!state.my_turn) pendingTile = null;

  const winner = state.players.find(player => player.name === state.winner);
  $("#match-score").textContent = state.finished
    ? `Partie terminée — objectif : ${state.score_target} points`
    : `Manche ${state.round_number} — ${state.score_target} points ` +
      `(ou ${state.zero_opponents_target} si les deux adversaires ont 0 point)`;
  $("#scoreboard").replaceChildren();
  state.players.forEach(player => {
    const item = document.createElement("div");
    item.className = `score-card ${player.is_current ? "current" : ""}`;
    const name = document.createElement("span");
    name.textContent = player.is_me ? `Toi — ${player.name}` : player.name;
    const score = document.createElement("strong");
    score.textContent = `${player.score} / ${player.target}`;
    item.append(name, score);
    if (
      state.minimum_points_to_activate > 0 &&
      !player.scoring_activated
    ) {
      const activation = document.createElement("small");
      activation.textContent =
        `Score inactif — manche gagnée à ${state.minimum_points_to_activate} pts minimum`;
      item.appendChild(activation);
    }
    $("#scoreboard").appendChild(item);
  });

  if (state.last_round) {
    const lastRound = state.last_round;
    if (lastRound.direct_win_reason === "date_points") {
      $("#round-message").textContent =
        `${lastRound.winner} gagne directement : les ${lastRound.round_points} points ` +
        `de la manche correspondent au jour ${lastRound.date_points_target} du mois.`;
    } else if (lastRound.direct_win_reason === "double_six") {
      $("#round-message").textContent =
        `${lastRound.winner} gagne la manche avec le double-six final et remporte la partie directement.`;
    } else if (lastRound.tied) {
      $("#round-message").textContent =
        `Manche ${lastRound.number} bloquée à égalité : aucun point marqué.`;
    } else if (lastRound.points_locked) {
      $("#round-message").textContent =
        `${lastRound.winner} gagne la manche avec ${lastRound.round_points} points, ` +
        `mais le seuil de ${state.minimum_points_to_activate} points n’est pas atteint : ` +
        "aucun point n’est ajouté au score.";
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

  const replayControls = $("#replay-controls");
  replayControls.hidden = !state.finished;
  if (state.finished) {
    const replay = state.replay;
    const offerButton = $("#replay-offer-btn");
    const acceptButton = $("#replay-accept-btn");
    const declineButton = $("#replay-decline-btn");
    if (state.is_creator) {
      offerButton.hidden = replay.offered;
      acceptButton.hidden = true;
      declineButton.hidden = true;
      $("#replay-message").textContent = replay.offered
        ? `En attente des réponses (${replay.accepted_count}/${replay.required_count}).`
        : "Tu peux proposer une nouvelle partie aux autres joueurs.";
    } else {
      offerButton.hidden = true;
      acceptButton.hidden = !replay.offered || replay.accepted_by_me;
      declineButton.hidden = !replay.offered || replay.accepted_by_me;
      $("#replay-message").textContent = !replay.offered
        ? "En attente d’une proposition du créateur."
        : replay.accepted_by_me
        ? `Tu as accepté. En attente des autres joueurs (${replay.accepted_count}/${replay.required_count}).`
        : "Le créateur propose une nouvelle partie.";
    }
  }

  const startingPlayer = state.players.find(player => player.is_current);
  $("#status").textContent = state.finished
    ? `🏆 ${state.winner} gagne avec ${winner ? winner.score : 0} points`
    : state.my_turn
    ? state.opening_tile
      ? `À toi de jouer — pose le plus petit double [${state.opening_tile.a}|${state.opening_tile.b}]`
      : "À toi de jouer"
    : "En attente du joueur suivant…";
  if (!state.finished && state.opening_tile && !state.my_turn) {
    $("#status").textContent =
      `${startingPlayer.name} commence avec le plus petit double`;
  }
  if (pendingTile && state.my_turn) {
    $("#status").textContent = "Choisis le côté du plateau où poser le domino";
  }

  $("#opponents").replaceChildren();
  state.players.filter(player => !player.is_me).forEach(player => {
    const item = document.createElement("div");
    item.className = `opp ${player.is_current ? "current" : ""}`;
    item.textContent = `👤 ${player.name} — ${player.count} tuiles`;
    $("#opponents").appendChild(item);
  });

  if (!animatingRemoteMove) placeTiles(state.board);

  // main
  $("#hand").innerHTML = state.hand
    .map(
      t => `
      <div class="tile-wrap ${pendingTile && pendingTile.a === t.a && pendingTile.b === t.b ? "selected" : ""}" data-a="${t.a}" data-b="${t.b}">
        ${renderTile(t, state.my_turn && (!state.opening_tile || state.opening_tile.a === t.a && state.opening_tile.b === t.b) ? "clickable" : "not-playable")}
      </div>`
    )
    .join("");

  document.querySelectorAll(".tile-wrap").forEach(wrap => {
    wrap.querySelector(".tile").onclick = () =>
      handleTileClick(+wrap.dataset.a, +wrap.dataset.b);
  });

  $("#pass-btn").disabled = !state.my_turn || state.finished;
  $("#placement-options").hidden = !pendingTile || !state.my_turn || state.finished;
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

  let extraX = 0;
  board.slice(0, path.length).forEach((tile, index) => {
    const { row, column } = path[index];
    const previous = path[index - 1];
    const previousTile = board[index - 1];
    const from = previous ?? { row, column: column - 1 };
    const horizontal = from.row === row;
    const reversed = horizontal
      ? column < from.column
      : row < from.row;
    const isDouble = tile.a === tile.b;
    const previousIsDoubleOnHorizontalRun =
      previous && previousTile.a === previousTile.b && !result[index - 1].horizontal;
    if (
      previous &&
      horizontal &&
      (isDouble || previousIsDoubleOnHorizontalRun)
    ) {
      extraX -= Math.sign(column - previous.column) * DOUBLE_SIDE_COMPRESSION;
    }
    const slotX = startX + column * TILE_LONG + extraX;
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

  if (result.length) {
    const minX = Math.min(...result.map(tile => tile.x));
    if (minX < PADDING) {
      result.forEach(tile => {
        tile.x += PADDING - minX;
      });
    }
    result.forEach(tile => {
      tile.x -= BOARD_LEFT_SHIFT;
    });
  }

  return result;
}

/* ---------- Init ---------- */

window.addEventListener("resize", () => {
  if (state && state.started) placeTiles(state.board);
});

$("#auth-form").addEventListener("submit", submitAuth);
$("#auth-switch-btn").onclick = () =>
  setAuthMode(authMode === "login" ? "register" : "login");
$("#create-btn").onclick = showCreateForm;
$("#create-form").addEventListener("submit", createGame);
$("#create-back-btn").onclick = showLobbyMenu;
$("#show-join-btn").onclick = showJoinForm;
$("#history-btn").onclick = showHistory;
$("#history-back-btn").onclick = showLobbyMenu;
$("#join-form").addEventListener("submit", joinGame);
$("#back-btn").onclick = showLobbyMenu;
$("#leave-room-btn").onclick = leaveRoom;
$("#logout-btn").onclick = logout;
$("#pass-btn").onclick = pass;
$("#zoom-out-btn").onclick = () => setBoardZoom(boardZoom - BOARD_ZOOM_STEP);
$("#zoom-in-btn").onclick = () => setBoardZoom(boardZoom + BOARD_ZOOM_STEP);
$("#zoom-reset-btn").onclick = () => setBoardZoom(1);
$("#replay-offer-btn").onclick = () => respondToReplay("offer");
$("#replay-accept-btn").onclick = () => respondToReplay("accept");
$("#replay-decline-btn").onclick = () => respondToReplay("decline");
$("#place-left-btn").onclick = () => placePendingTile("left");
$("#place-right-btn").onclick = () => placePendingTile("right");
$("#voice-toggle-btn").onclick = toggleVoice;
$("#voice-listen-btn").onclick = enableVoicePlayback;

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