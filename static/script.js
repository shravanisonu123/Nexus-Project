const socket = io();
const board = document.getElementById("board");
if (board) socket.emit("join", { room: board.dataset.boardId });

// ------------------ Drag and Drop ------------------
let draggedCard = null;

document.querySelectorAll(".card").forEach(card => {
  card.addEventListener("dragstart", e => {
    // Prevent drag if clicking a button inside the card
    if (e.target.tagName === "BUTTON" || e.target.closest("button")) {
      e.preventDefault();
      return;
    }
    draggedCard = card;
    e.dataTransfer.setData("card_id", card.dataset.cardId);
    card.style.opacity = "0.5";
  });
});

document.querySelectorAll(".list .cards").forEach(list => {
  list.addEventListener("dragover", e => e.preventDefault());

  list.addEventListener("drop", e => {
    e.preventDefault();
    const cardId = e.dataTransfer.getData("card_id");
    const card = document.querySelector(`[data-card-id='${cardId}']`);
    if (!card) return;

    const newListId = list.parentElement.dataset.listId;
    list.appendChild(card);
    card.style.opacity = "1";

    // Send new position to server
    const cards = Array.from(list.querySelectorAll(".card"));
    const newPosition = cards.indexOf(card);

    fetch(`/move_card/${cardId}/${newListId}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ new_position: newPosition })
    });

    socket.emit("move_card", { card_id: cardId, new_list_id: newListId });
  });
});

document.addEventListener("dragend", () => {
  if (draggedCard) draggedCard.style.opacity = "1";
});

// ------------------ Socket.IO Updates ------------------
socket.on("card_moved", data => {
  const card = document.querySelector(`[data-card-id='${data.card_id}']`);
  const targetList = document.querySelector(`[data-list-id='${data.new_list_id}'] .cards`);
  if (card && targetList) targetList.appendChild(card);
});
