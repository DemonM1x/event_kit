# API

`generated/schema.ts` создаётся только командой `npm run generate:api` из `../contracts/openapi.json`. Сгенерированный файл следует коммитить. Не редактировать вручную.

F1 добавит общий типизированный `openapi-fetch` transport, access/refresh/CSRF, обработку ошибок, role guards и auth context. F0 намеренно не содержит неполноценной авторизации или альтернативного HTTP-клиента.
