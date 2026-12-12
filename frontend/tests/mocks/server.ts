import { setupServer } from 'msw/node';
import { http, HttpResponse } from 'msw';
import config from '../../public/config.json';
import reference from '../../../contracts/examples/getReference/response.json';
import ready from '../../../contracts/examples/healthReady/response.json';

export const server = setupServer(
  http.get('http://localhost:5173/config.json', () => HttpResponse.json(config)),
  http.get('http://localhost:5173/api/v1/reference', () => HttpResponse.json(reference)),
  http.get('http://localhost:5173/health/ready', () => HttpResponse.json(ready)),
);
