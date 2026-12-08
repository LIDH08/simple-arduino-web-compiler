// Projeto de teste do Arduino Web
// Verifica: compilação ESP32-S3, ficheiro .h extra, flags do arduino-web.json
// e instalação automática de biblioteca (ArduinoJson).
#include <ArduinoJson.h>
#include "config.h"

uint32_t contador = 0;

void setup() {
  Serial.begin(115200);
  delay(1000);
  Serial.println("Arduino Web - teste OK");
  Serial.printf("Versao do teste: %d\n", VERSAO_TESTE);  // vem das flags
  pinMode(PINO_LED, OUTPUT);
}

void loop() {
  digitalWrite(PINO_LED, !digitalRead(PINO_LED));

  JsonDocument doc;
  doc["contador"] = contador++;
  doc["uptime_s"] = millis() / 1000;
  serializeJson(doc, Serial);
  Serial.println();

  delay(INTERVALO_MS);
}
