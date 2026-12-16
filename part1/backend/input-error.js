export class InputError extends Error {}

export class CapacityError extends Error {
  constructor() {
    super('The explorer is busy reading PostgreSQL. Retry in a moment.');
  }
}
