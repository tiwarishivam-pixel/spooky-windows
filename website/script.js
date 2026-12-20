const replies = [
  "Click Share in the top right, then enter the email address of the person you want to invite.",
  "Select the title, then click the B on the left of the toolbar. Ctrl + B works too.",
  "The 2 is the slope. Every time x increases by 1, y increases by 2. The line crosses the y-axis at 3."
];
const choices = document.querySelectorAll(".options button");
const preview = document.querySelector(".preview");
choices.forEach((button, index) => {
  button.addEventListener("click", () => {
    choices.forEach(choice => choice.setAttribute("aria-pressed", String(choice === button)));
    preview.dataset.example = index;
    preview.querySelector(".caption p").textContent = replies[index];
  });
});

function showLinkedQuestion() {
  if (location.hash === "#key") document.getElementById("key").open = true;
}
showLinkedQuestion();
window.addEventListener("hashchange", showLinkedQuestion);
document.querySelectorAll('a[href="#key"]').forEach(link => {
  link.addEventListener("click", () => { document.getElementById("key").open = true; });
});

const notice = document.querySelector(".notice");
let timeout;
document.querySelectorAll("a[download]").forEach(link => {
  link.addEventListener("click", () => {
    notice.textContent = "When the download finishes, open SpookySetup.exe on your Windows PC.";
    notice.hidden = false;
    clearTimeout(timeout);
    timeout = setTimeout(() => { notice.hidden = true; }, 7000);
  });
});
