export const byId = id => document.getElementById(id);

export function count(number, noun) {
  return `${number.toLocaleString()} ${noun}${number === 1 ? '' : 's'}`;
}

export function showStatus(id, message, isError = false) {
  const node = byId(id);
  node.textContent = message;
  node.hidden = !message;
  node.classList.toggle('error', isError);
}

export function element(tag, value, className) {
  const node = document.createElement(tag);
  if (value != null) node.textContent = value;
  if (className) node.className = className;
  return node;
}

export function table(headers, rows) {
  const wrapper = element('div', null, 'table-wrap');
  const grid = element('table');
  const heading = grid.createTHead().insertRow();
  for (const name of headers) {
    const cell = element('th', name);
    cell.scope = 'col';
    heading.append(cell);
  }
  const body = grid.createTBody();
  for (const row of rows) {
    const record = body.insertRow();
    for (const value of row) {
      const cell = record.insertCell();
      if (value instanceof Node) cell.append(value);
      else if (value === null) cell.append(element('span', 'NULL', 'muted'));
      else cell.textContent = value ?? '';
    }
  }
  wrapper.append(grid);
  return wrapper;
}
