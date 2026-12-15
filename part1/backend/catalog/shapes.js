const MAX_DEPTH = 5;
const MAX_FIELDS = 40;
const MAX_ARRAY_ITEMS = 25;
const MAX_NODES = 250;

function observe(variants, value, depth, budget) {
  const type = value === null ? 'null' : Array.isArray(value) ? 'array' : typeof value;
  if (!variants.has(type)) {
    variants.set(type, { type, observed: 0 });
  }
  const variant = variants.get(type);
  variant.observed++;
  if (type !== 'object' && type !== 'array') return;
  if (depth === MAX_DEPTH) {
    variant.truncated = true;
    return;
  }
  if (type === 'array') {
    variant.items ??= new Map();
    if (value.length > MAX_ARRAY_ITEMS) variant.truncated = true;
    for (const item of value.slice(0, MAX_ARRAY_ITEMS)) {
      observe(variant.items, item, depth + 1, budget);
    }
    return;
  }
  variant.properties ??= new Map();
  for (const [name, property] of Object.entries(value)) {
    if (!variant.properties.has(name)) {
      if (variant.properties.size === MAX_FIELDS || budget.remaining === 0) {
        variant.truncated = true;
        continue;
      }
      budget.remaining--;
      variant.properties.set(name, { observed: 0, variants: new Map() });
    }
    const field = variant.properties.get(name);
    field.observed++;
    observe(field.variants, property, depth + 1, budget);
  }
}

function toShape(variants) {
  return [...variants.values()].sort((a, b) => a.type.localeCompare(b.type)).map(variant => {
    const { observed, properties, items, ...shape } = variant;
    if (properties) {
      shape.properties = [...properties.entries()].sort(([a], [b]) => a.localeCompare(b))
        .map(([name, field]) => ({
          name, optional: field.observed < observed, variants: toShape(field.variants)
        }));
    }
    if (items) shape.items = toShape(items);
    return shape;
  });
}

export function inferShape(values) {
  const variants = new Map();
  const budget = { remaining: MAX_NODES };
  for (const value of values) observe(variants, value, 0, budget);
  return toShape(variants);
}
