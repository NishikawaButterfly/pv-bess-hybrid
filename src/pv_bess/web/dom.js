// The few things that the page does with its elements. Whatever comes from a file or from the
// server is set as text, so that it never becomes markup.

export const byId = (id) => document.getElementById(id);

export function create(name, text = "", className = "") {
  const element = document.createElement(name);
  element.textContent = text;
  if (className !== "") {
    element.className = className;
  }
  return element;
}

// A number, and its unit set back a little.
export function setQuantity(element, number, unit) {
  element.replaceChildren(number, " ", create("small", unit));
}

export function fillTable(container, labels, rows) {
  const table = document.createElement("table");
  const head = table.createTHead().insertRow();
  for (const label of labels) {
    const cell = create("th", label);
    cell.scope = "col";
    head.append(cell);
  }
  const body = table.createTBody();
  for (const [first, ...values] of rows) {
    const cell = create("th", first);
    cell.scope = "row";
    body.insertRow().append(cell, ...values.map((value) => create("td", value)));
  }
  container.replaceChildren(table);
}
