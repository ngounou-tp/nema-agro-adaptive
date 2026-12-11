# LinkedIn drafts for NEMA-Agro (edit freely, add one real screenshot, never a key or private data)

## Post 1: the problem and the data

In Cameroon, a lot of farm produce is bought and sold through WhatsApp messages like this one:

"Message: yams dey for Mundemba, 100 kg, 100000 frs for everything, fresh fresh. E go ready tumoro. WhatsApp 671 59 00 38"

Bags, basins, prices per unit or per kg, French, English and Pidgin in the same chat. For the Adaptive Intelligence Challenge by Adaption I am teaching a small open model to turn these messages into clean, structured offers for NEMA, our agricultural marketplace.

Step one was the data: generators with exact labels, real WFP market prices for Cameroon, and a test set frozen before any training.

#AdaptiveIntelligence #Adaption #AgriTech #Cameroon #OpenSource #LLM

## Post 2: the results

Results are in. On a held-out benchmark (CamAgriBench v1), the adapted model scores 97% against 62% for the base model (+35 points) and 61% for the base model given 3 solved examples.

Trained with Adaption's Adaptive Data and AutoScientist (win rate 90% against the base). The benchmark notebook is public and reproducible: https://www.kaggle.com/code/patriciatchuinteu/nema-agro-eval

#AdaptiveIntelligence #Adaption #AgriTech #Cameroon #OpenSource #LLM

## Post 3: try it

NEMA-Agro is public:
- Model: https://huggingface.co/ngounou-tp/nema-agro-lora
- Dataset: https://huggingface.co/datasets/ngounou-tp/nema-agro-dataset
- Live demo: https://huggingface.co/spaces/ngounou-tp/nema-agro-demo

Paste a message in French, English or Pidgin and compare with the base model side by side. Next: plugging it into the NEMA offer form so sellers only have to confirm.

#AdaptiveIntelligence #Adaption #AgriTech #Cameroon #OpenSource #LLM
