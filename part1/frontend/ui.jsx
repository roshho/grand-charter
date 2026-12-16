import React from 'react';

export function count(number, noun) {
  return `${number.toLocaleString()} ${noun}${number === 1 ? '' : 's'}`;
}

export function Status({ id, message, error, className = 'status' }) {
  return <p id={id} className={error ? `${className} error` : className}
    role="status" hidden={!message}>{message}</p>;
}

export function Table({ headers, rows, rowProps }) {
  return <div className="table-wrap">
    <table>
      <thead><tr>{headers.map((name, index) => <th key={index} scope="col">{name}</th>)}</tr></thead>
      <tbody>{rows.map((row, index) => <tr key={index} {...rowProps?.(index)}>
        {row.map((value, column) => <td key={column}>{value === null ? <span className="muted">NULL</span> : value}</td>)}
      </tr>)}</tbody>
    </table>
  </div>;
}

export function Detail({ title, children }) {
  return <section className="detail-section"><h4>{title}</h4>{children}</section>;
}

export function Entry({ title, subtitle, children, ...props }) {
  return <details className="object-entry" {...props}>
    <summary><strong>{title}</strong><span className="muted">{subtitle}</span></summary>
    {children}
  </details>;
}

export function Pagination({ id, label, start, end, total, page, setPage, hide = false }) {
  return <nav id={`${id}-pagination`} aria-label={label} hidden={hide}>
    <button id={`${id}-previous`} type="button" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
    <span id={`${id}-page`} role="status">{start + 1}–{end} of {total}</span>
    <button id={`${id}-next`} type="button" disabled={end >= total} onClick={() => setPage(page + 1)}>Next</button>
  </nav>;
}
