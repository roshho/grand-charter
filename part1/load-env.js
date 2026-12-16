import { loadEnvFile } from 'node:process';

// Shell variables take precedence, followed by the app and repository files.
for (const relativePath of ['.env', '../.env']) {
  try {
    loadEnvFile(new URL(relativePath, import.meta.url));
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
  }
}
