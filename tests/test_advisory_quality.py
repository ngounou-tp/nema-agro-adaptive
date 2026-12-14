"""Quality rules for the free-text advisory rows (src/advisory_quality.py). Run:  python -m unittest tests.test_advisory_quality"""
from __future__ import annotations

import unittest

from src.advisory_quality import language_mix, problem, topic_of

# the two examples of configs/advisory_prompt_agro.txt: they must pass
COCOA = {"prompt": "Abeg, my cocoa pod dem di turn black and rotten for tree. Wetin I go do?",
         "completion": "This looks like black pod disease, which spreads fast in wet weather. Every week, pick all the "
                       "sick pods and bury them away from the trees. Prune the trees so air and sun can pass, and "
                       "harvest ripe pods often. If many pods are affected, ask an extension officer which registered "
                       "treatment to use, and always wear protective equipment when spraying."}
MAIZE = {"prompt": "Bonjour, comment bien sécher mon maïs pour éviter les moisissures ?",
         "completion": "Séchez les épis ou les grains au soleil sur une bâche ou une claie, jamais à même le sol. "
                       "Remuez plusieurs fois par jour et couvrez la nuit ou en cas de pluie. Stockez-le ensuite dans "
                       "des sacs propres, sur des palettes : un grain mal séché peut développer des aflatoxines."}


def row(prompt, completion):
    return {"prompt": prompt, "completion": completion}


class ProblemTests(unittest.TestCase):
    def test_the_prompt_examples_pass(self):
        self.assertIsNone(problem(COCOA))
        self.assertIsNone(problem(MAIZE))

    def test_rows_seen_in_the_first_augmented_dataset_are_rejected(self):
        gst = row("You copy fields from an Indian GST invoice into JSON. Copy exactly what is printed.",
                  "The supplier and the farm inputs are listed with their GST amounts.")
        chem = row("What is Cobalt(2+) Diperchlorate? Is it used on farms?", "Cobalt perchlorate is a salt used in labs.")
        image = row("You are an agronomist assisting smallholder farmers. Analyze the uploaded specimen file "
                    "'Crec Hlb 4102.Jpg' and write a diagnosis.", "The leaf shows mottling typical of a citrus disease.")
        essay = row("Provide a comprehensive guide on how to start an agricultural business.", "Farming. " * 200)
        heading = row("Explain the importance of tractors in farming.", "# Why tractors matter\n\nTractors save time on the farm.")
        self.assertEqual(problem(gst), "off_topic")
        self.assertEqual(problem(chem), "off_topic")
        self.assertEqual(problem(image), "needs_an_image")
        self.assertEqual(problem(essay), "too_long")
        self.assertEqual(problem(heading), "markup")
        uganda = row("Agricultural evidence task - UG|Eastern Highlands - Carrot - calendar interval membership",
                     "No, 15 December does not fall within the harvesting window for carrot in Eastern Highlands, Uganda.")
        tool = row("Extract the farm questions from the document.", '<tool_call> {"name": "Extractor"} </tool_call>')
        self.assertEqual(problem(uganda), "off_topic")
        self.assertEqual(problem(tool), "markup")

    def test_neighbouring_countries_are_in_scope(self):
        self.assertIsNone(problem(row("Can I sell my maize to buyers from Nigeria or Chad?",
                                      "Yes, many buyers come from Nigeria and Chad. Sell together through your GIC, "
                                      "weigh in kg and agree the price before loading.")))

    def test_rows_from_a_general_pool_must_be_about_cameroon(self):
        jordan = row("Agricultural evidence task - JO|Middle Badia - broad bean - sowing window",
                     "No, 15 August does not fall within the recorded sowing window for broad bean in Middle Badia.")
        bafoussam = row("When should I plant irish potato around Bafoussam?",
                        "In the Western highlands, plant at the start of the rains, about mid-March.")
        self.assertIsNone(problem(jordan))  # written for us, it would pass: the region rule is for pooled rows only
        self.assertEqual(problem(jordan, require_region=True), "not_about_cameroon")
        self.assertIsNone(problem(bafoussam, require_region=True))

    def test_not_about_farming(self):
        self.assertEqual(problem(row("How do I renew my passport?", "Go to the police station with two photos.")),
                         "not_about_farming")

    def test_task_prefix_and_json_answers_belong_to_the_structured_tasks(self):
        self.assertEqual(problem(row("Task: agro_unit_price. Work it out.", "The price is fair for maize.")), "task_prefix")
        self.assertEqual(problem(row("My maize price?", '{"price": 1}')), "markup")

    def test_invented_chemical_dose_is_rejected_but_a_copied_label_dose_is_kept(self):
        invented = row("How much herbicide for my maize field?",
                       "Mix 100 mL per 15 L sprayer of the herbicide and spray in the morning.")
        copied = row("The label of my registered herbicide says 100 mL per 15 L sprayer. Is that right for maize?",
                     "Yes: follow the label, 100 mL per 15 L sprayer, wear gloves, mask, goggles and boots.")
        compost = row("How much compost for my tomato plants?", "Put about 2 kg of compost in each planting hole.")
        self.assertEqual(problem(invented), "chemical_dose")
        self.assertIsNone(problem(copied))
        self.assertIsNone(problem(compost))

    def test_doses_written_with_a_product_name_or_local_measures_are_rejected(self):
        for text in ("Mettez 200 kg de NPK par hectare au semis.", "Apply 200 kg of NPK per hectare.",
                     "Apply 2 bags of urea per hectare.", "Mix 2 tablespoons of insecticide in 15 litres of water.",
                     "Utilisez la bouillie bordelaise: 2 bouchons dans 15 litres d'eau.",
                     "Spray 50 mL of glyphosate per 15 L sprayer."):
            self.assertEqual(problem(row("How much should I use on my maize farm?", text)), "chemical_dose", text)

    def test_seed_rates_and_manure_amounts_are_not_doses(self):
        for text in ("Sow about 25 kg of maize seed per hectare, in rows.",
                     "Put 2 bags of well-rotted manure per hectare before planting.",
                     "Mettez 2 kg de compost par trou de plantation."):
            self.assertIsNone(problem(row("How do I plant my maize farm?", text)), text)

    def test_farm_words_that_look_like_countries_stay(self):
        for text in ("In the Sudano-Sahelian zone, sow maize at the start of the rains.",
                     "Turkey chicks need warmth on the farm for their first weeks.",
                     "Mexican sunflower (Tithonia) makes a good green manure for your maize field."):
            self.assertIsNone(problem(row("Advice for my farm in the north?", text)), text)

    def test_empty(self):
        self.assertEqual(problem(row("", "x")), "empty")


class TopicAndLanguageTests(unittest.TestCase):
    def test_topics(self):
        self.assertEqual(topic_of(COCOA["prompt"] + COCOA["completion"]), "pests and diseases")
        self.assertEqual(topic_of(MAIZE["prompt"] + MAIZE["completion"]), "post-harvest")
        self.assertEqual(topic_of("Our GIC wants to record member deliveries and contributions."), "cooperative management")
        self.assertEqual(topic_of("Hello"), "other")

    def test_language_mix(self):
        mix = language_mix([{"lang": "fr"}, {"lang": "fr"}, {"lang": "en"}, {"lang": "pcm"}])
        self.assertEqual(mix, {"en": 0.25, "fr": 0.5, "pcm": 0.25})


if __name__ == "__main__":
    unittest.main()
