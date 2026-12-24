---
entity_type: aristas_lote
aristas:
- id: arista/pe-mila-implementa-mou-2010
  origen_id: pe/res-smv/107-2010
  destino_id: mila/mou/2010-supervisores
  tipo: IMPLEMENTA_ACUERDO
  nivel_confianza: verificado_humano
  justificacion: La Resolución CONASEV Nº 107-2010-EF/94.01.1 (SPIJ H1018854) implementa en el Perú el esquema de
    enrutamiento intermediado sustentado en el MOU de supervisores MILA del 15/01/2010.
- id: arista/co-mila-implementa-mou-2010
  origen_id: co/decreto/2555-2010/art/2-15-6-2-3@2010-11-04
  destino_id: mila/mou/2010-supervisores
  tipo: IMPLEMENTA_ACUERDO
  nivel_confianza: llm
  justificacion: El art. 2.15.6.2.3 del Decreto 2555 de 2010 (adicionado por el Decreto 4087 de 2010) exige, para la
    integración de bolsas, los acuerdos específicos entre proveedores de infraestructura y el de enrutamiento intermediado.
  ancla_en: origen
  ancla_texto: 'el de enrutamiento intermediado suscrito entre los intermediarios de valores locales y extranjeros para acceder a los respectivos sistemas'
- id: arista/pe-mila-reglamenta-lmv
  origen_id: pe/res-smv/107-2010
  destino_id: pe/dl/861
  tipo: REGLAMENTA
  nivel_confianza: verificado_humano
  justificacion: El Reglamento del MILA desarrolla las facultades previstas en la Ley del Mercado de Valores (DL
    Nº 861) sobre facilidades de negociación bursátil.
- id: arista/pe-co-mila-armoniza
  origen_id: pe/res-smv/107-2010/art/1@2019-03-04
  destino_id: co/decreto/2555-2010/art/2-15-6-2-3@2010-11-04
  tipo: ARMONIZA_CON
  nivel_confianza: llm
  justificacion: Ambas disposiciones tratan el enrutamiento intermediado transfronterizo entre BVL/CAVALI (Perú)
    y bvc/deceval (Colombia) en el MILA.
  ancla_en: destino
  ancla_texto: 'el de enrutamiento intermediado suscrito entre los intermediarios de valores locales y extranjeros para acceder a los respectivos sistemas'
- id: arista/co-ley964-desarrolla-const335
  origen_id: co/ley/964-2005/art/1@2005-07-08
  destino_id: co/const/1991/art/335@1991-07-07
  tipo: DESARROLLA
  nivel_confianza: verificado_humano
  justificacion: La Ley Marco 964 de 2005 desarrolla el mandato del Art. 335 constitucional sobre intervención del
    Estado en la actividad bursátil.
- id: arista/co-d2555-reglamenta-ley964
  origen_id: co/decreto/2555-2010
  destino_id: co/ley/964-2005
  tipo: REGLAMENTA
  nivel_confianza: verificado_humano
  justificacion: El Decreto Único 2555 de 2010 reglamenta la Ley Marco del Mercado de Valores (Ley 964 de 2005).
- id: arista/co-eosf-desarrolla-const335
  origen_id: co/dl/663-1993/art/53@2013-07-15
  destino_id: co/const/1991/art/335@1991-07-07
  tipo: DESARROLLA
  nivel_confianza: verificado_humano
  justificacion: El Art. 53 del EOSF desarrolla la exigencia constitucional de autorización estatal previa para
    ejercer la actividad financiera.
- id: arista/eq-secreto-bancario-pe-co
  origen_id: pe/const/1993/art/2-5@2026-07-27
  destino_id: co/const/1991/art/15@1991-07-07
  tipo: EQUIVALENTE_FUNCIONAL
  nivel_confianza: verificado_humano
  justificacion: Garantía constitucional del secreto bancario en Perú (Art. 2 inc. 5) y reserva de documentos privados
    / reserva bancaria en Colombia (Art. 15).
- id: arista/eq-legalidad-sancionadora-pe-co
  origen_id: pe/const/1993/art/2-24-d@1993-12-31
  destino_id: co/const/1991/art/29@1991-07-07
  tipo: EQUIVALENTE_FUNCIONAL
  nivel_confianza: verificado_humano
  justificacion: Principio constitucional de legalidad y tipicidad sancionadora en Perú (Art. 2 inc. 24 literal
    d) y debido proceso/legalidad en Colombia (Art. 29).
- id: arista/eq-libre-competencia-pe-co
  origen_id: pe/const/1993/art/61@1993-12-31
  destino_id: co/const/1991/art/333@1991-07-07
  tipo: EQUIVALENTE_FUNCIONAL
  nivel_confianza: verificado_humano
  justificacion: Mandato constitucional de libre competencia y control del abuso de posición dominante en Perú (Art.
    61) y Colombia (Art. 333).
- id: arista/eq-supervision-financiera-pe-co
  origen_id: pe/const/1993/art/87@2026-07-27
  destino_id: co/const/1991/art/335@1991-07-07
  tipo: EQUIVALENTE_FUNCIONAL
  nivel_confianza: verificado_humano
  justificacion: Base constitucional de la supervisión y autorización estatal de entidades financieras (Art. 87
    Constitución Perú vs Art. 335 Constitución Colombia).
- id: arista/eq-hechos-importancia-pe-co
  origen_id: pe/ds/020-2023-ef/art/30@2023-02-11
  destino_id: co/decreto/2555-2010/art/5-2-4-3-1@2021-02-10
  tipo: EQUIVALENTE_FUNCIONAL
  nivel_confianza: llm
  justificacion: 'Deber de transparencia continua de emisores: Hechos de Importancia en Perú (Art. 30 TUO LMV) frente
    a Información Relevante en Colombia (Art. 5.2.4.3.1 Decreto 2555 de 2010, texto del Decreto 151 de 2021).'
  ancla_en: destino
  ancla_texto: 'Todo emisor deberá divulgar, en los términos aquí establecidos, los hechos y actos descritos en este artículo'
- id: arista/eq-sanciones-valores-pe-co
  origen_id: pe/ds/020-2023-ef/art/344@2023-02-11
  destino_id: co/ley/964-2005/art/52@2010-07-01
  tipo: EQUIVALENTE_FUNCIONAL
  nivel_confianza: llm
  justificacion: Criterios de graduación de las sanciones en el mercado de valores (Art. 344 TUO LMV en Perú frente a
    Art. 52 Ley 964 de 2005 en Colombia).
  ancla_en: destino
  ancla_texto: 'Las sanciones por las infracciones administrativas definidas en el capítulo anterior, se graduarán atendiendo los siguientes criterios'
- id: arista/eq-autorizacion-bancaria-pe-co
  origen_id: pe/ley/26702/art/11@2008-06-28
  destino_id: co/dl/663-1993/art/53@2013-07-15
  tipo: EQUIVALENTE_FUNCIONAL
  nivel_confianza: verificado_humano
  justificacion: Exigencia de autorización previa del supervisor financiero para captar recursos del público (Art.
    11 Ley 26702 SBS vs Art. 53 EOSF SFC).
- id: arista/eq-sanciones-bancarias-pe-co
  origen_id: pe/ley/26702/art/361@2004-03-03
  destino_id: co/dl/663-1993/art/208@2010-07-01
  tipo: EQUIVALENTE_FUNCIONAL
  nivel_confianza: verificado_humano
  justificacion: Régimen sancionatorio administrativo sobre entidades financieras vigiladas (Art. 361 Ley 26702
    SBS vs Art. 208 EOSF SFC).
---

# Aristas de Integración MILA y Equivalencias Funcionales Perú–Colombia

Conecta el núcleo normativo peruano con el marco regional MILA y con sus equivalentes funcionales en Colombia (SUIN-Juriscol), habilitando consultas comparadas y trazabilidad transfronteriza.
