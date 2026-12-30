/**
 * An error with a message that the user may read, and the HTTP status that belongs to it.
 *
 * Any other error is a mistake in our own code. The server hides those details from the page and writes them to its log.
 */
export class WebError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}
