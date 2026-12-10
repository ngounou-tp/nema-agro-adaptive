# LinkedIn drafts for NEMA-Agro (edit freely, add one real screenshot, never a key or private data)

## Post 1: the problem and the data

In Cameroon, a lot of farm produce is bought and sold through WhatsApp messages like this one:

"Message: Selling 8 kilos onions, Ebolowa Available on 9 May. WhatsApp 675 89 62 96"

Bags, basins, prices per unit or per kg, French, English and Pidgin in the same chat. For the Adaptive Intelligence Challenge by Adaption I am teaching a small open model to turn these messages into clean, structured offers for NEMA, our agricultural marketplace.

Step one was the data: generators with exact labels, real WFP market prices for Cameroon, and a test set frozen before any training.

#AdaptiveIntelligence #Adaption #AgriTech #Cameroon #OpenSource #LLM

## Post 2: the results

Results are in. On a held-out benchmark (CamAgriBench v1), the adapted model scores 66% against 42% for the base model (+23 points) and 52% for the base model given 3 solved examples.

Trained with Adaption's Adaptive Data and AutoScientist (win rate 83% against the base). The benchmark notebook is public and reproducible: https://www.kaggle.com/code/patriciatchuinteu/nema-agro-eval

#AdaptiveIntelligence #Adaption #AgriTech #Cameroon #OpenSource #LLM

## Post 3: try it

NEMA-Agro is public:
- Model: 
- Dataset: 
- Live demo: https://huggingface.co/spaces/ngounou-tp/nema-agro-demo

Paste a message in French, English or Pidgin and compare with the base model side by side. Next: plugging it into the NEMA offer form so sellers only have to confirm.

#AdaptiveIntelligence #Adaption #AgriTech #Cameroon #OpenSource #LLM
