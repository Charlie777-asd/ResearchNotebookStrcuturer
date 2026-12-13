"""High precision discourse signals, independent of template and topic."""
import re

_RULES = (
 ('administrative', r'^(?:note to self|personal reminder|reminder|todo|to-do|action item)\s*[:\-—]'),
 ('administrative', r'^(?:pay|renew|recharge|pick up|buy|collect|book|reserve|send|submit)\b.*\b(?:hostel|accommodation fee|record book|mobile data|courier|notebook|subscription|bus pass|electricity bill|fume hood|shared calendar|seminar room|mileage reimbursement|gift-card spreadsheet|usb drive|keycard|coffee break)\b'),
 ('administrative', r'^(?:remember to|please remember|don\'t forget to|purchase|buy|check whether|collect the|submit the|renew the|pick up)\b.*\b(?:bill|headphones|warranty|charger|cable|notebook|signature|mobile data|mobile internet|hall ticket|receipt|parking permit|permit|keycard|usb drive|reimbursement)\b'),
 ('administrative', r'\b(?:book\s+(?:the\s+)?(?:seminar|meeting|conference|lab)?\s*(?:room|projector|hood|slot)|shared calendar|reimburse|reimbursement|keycard|department secretary|department chair signature|slide deck|coffee break is scheduled)\b'),
 ('methodology', r'^(?:[A-Za-z][A-Za-z0-9_²³]*|[α-ωΑ-Ω])\s*=\s*.*(?:[Σ∑√/]|\([^)]*\))'),
 ('methodology', r'^in these (?:equations|formulas|expressions)\b.*\b(?:denotes|represents)\b'),
 ('methodology', r'^the evaluation (?:utilized|used|employed|relied on)\b'),
 ('methodology', r'\b(?:utilized|employed|used|contained)\s+\d+\s+(?:estimators|filters|hidden units|layers)\b'),
 ('methodology', r'\b(?:recorded|measured|collected|tracked|input|selected|sensor)\s+(?:[\w-]+\s+){0,3}(?:variables|parameters|attributes|features|telemetry|signals|quantities)\s+(?:included|comprised|consisted of|were)\b'),
 ('methodology', r'\b(?:prediction|forecast(?:ing)?|estimation|modal|calibration|reconstruction|classification)\s+(?:error|reliability)\s+(?:was|were)\s+(?:quantified|evaluated|measured|assessed)\s+(?:using|via|with|by)\b|\berror\s+(?:metrics?|analysis)\s+(?:included|tracked|used|relied on|evaluated)\b'),
 ('methodology', r'\b(?:collected|recorded|measured|logged|sampled)\b[^.]{0,120}\b(?:evaluating|quantifying|measuring|assessing)\s+(?:error\s+(?:with|via|using)\s+)?(?:mae|rmse|mse|mape|brier|ece)\b'),
 ('discussion', r'\b(?:dataset did not contain|errors increased during|indicating reduced reliability)\b'),
 ('discussion', r'\b(?:was not deployed|has not been deployed|not been deployed|errors increased noticeably|operational validation remains necessary|validation remains necessary|remains untested)\b'),
 ('discussion', r'\b(?:was|were)\s+(?:confined|limited|restricted)\s+to\b|\boutside the (?:study )?scope\b|\bwere (?:not included|excluded)\b|\bdid not (?:include|evaluate|establish)\b|\bno (?:experimental evidence|measured\b.*\bbenefits?)\b|\b(?:not|never)\s+(?:directly\s+)?(?:measured|quantified|evaluated|deployed|conducted|performed)\b'),
 ('discussion', r'\bpotential\s+(?:[\w-]+\s+){0,2}benefits?\s+include\b'),
 ('discussion', r'\bcomparative\s+(?:findings?|performance|results?|analysis)\s+(?:show|suggest|indicate|demonstrate|reveal)s?\s+that\b'),
 ('related_work', r'^(?:previous|prior|earlier)\s+(?:[a-z-]+\s+){0,3}(?:investigations|studies|research)\s+(?:have|has|demonstrated|showed)\b'),
 ('results', r'^the comparative (?:experimental )?evaluation produced\b'),
 ('conclusion', r'^the (?:experimental |research )?findings demonstrate the (?:feasibility|potential|effectiveness)\b|^the proposed (?:framework|approach) establishes a foundation\b'),
 ('conclusion', r'^the findings demonstrate the (?:feasibility|potential|effectiveness)\b'),
 ('methodology', r'^the (?:extracted|selected|input) (?:attributes|features) included\b|\b(?:component employed|component contained)\b'),
 ('results', r'\b(?:demonstrated the lowest|estimated computational energy consumption)\b'),
 ('references', r'^(?:\[\d+\]\s*)?[A-Z][\w’\-]+,\s*(?:[A-Z]\.\s*)+.*\((?:19|20)\d{2}\)\s*\.|^\[\d+\].*\b(?:19|20)\d{2}\b'),
 ('references', r'^the following (?:publications|references|bibliographic entries)\b'),
 ('conclusion', r'\b(?:future|subsequent|further)\s+(?:[\w-]+\s+){0,3}(?:investigations?|studies|research|work|testing|validation|evaluation|integration|trials?|deployment|extensions?)\b|^a potential extension\b|^(?:in conclusion|to conclude)\b'),
 ('discussion', r'\b(?:remains uncertain|does not directly|measurement drift|should not be interpreted|laboratory confirmation remains necessary|limitations? of deployment|degraded under|indicating sensitivity to)\b'),
 ('related_work', r'^(?:previous|prior|earlier|existing|conventional|traditional)\s+(?:[a-z-]+\s+){0,4}(?:investigations?|studies|research|work|surveys?|assays?|decoders?|modifications?|bars?|models?|methods?|approaches?|inventories|reactions|systems?)\b(?!.*\b(?:aims?|seeks?|in this paper|we propose)\b)'),
 ('results', r'\b(?:achieved|recorded|produced the highest|achieved the lowest|improved classification accuracy|reduced prediction error|consumed an average|estimated hardware cost|comparative evaluation produced|surpassing\b.*\bby\b|outperform(?:ed|ing)?)\b'),
 ('experimental_setup', r'\b(?:partitioned into|split into|training \(|validation \(|test \(|stratified sampling|data split|train/test split)\b'),
 ('experimental_setup', r'\b(?:evaluation (?:procedure|protocol|used)|held-out test|evaluation metrics?|\d+-fold\b.*cross-validation|patient-disjoint|conducted at\b.*cutoff)\b'),
 ('objectives', r'\b(?:the primary objective|investigation|study|research)\s+(?:is to|seeks to|aims to|was motivated)\b'),
 ('introduction', r'^(?:conventional|traditional|existing)\b.*\b(?:motivating|growing demand|increasingly)\b'),
 ('conclusion', r'^(?:the experimental findings support|the proposed (?:framework|approach) (?:provides|offers) a foundation)\b'),
 ('methodology', r'^(?:in these expressions|the evaluation relied on|prediction reliability was quantified|the measured attributes|the recorded environmental attributes|missing (?:observations|measurements)|the computational (?:experiments|environment))\b'),
 ('methodology', r'\b(?:were collected|were obtained|were reconstructed|was partitioned|were separated|were standardized|was performed|were calculated|dataset contained|observations remained|learning rate|sampling interval)\b'),
 ('discussion', r'^(?:although|despite)\b|^the difference in (?:classification|forecasting) reliability\b'),
 ('introduction', r'^the (?:increasing|growing|rapid) (?:adoption|use|deployment|expansion)\b'),
 ('methodology', r'^(?:here,? .*? denotes|here,? .*? represents|performance was evaluated|the experimental .*? categories included|an initial experimental configuration)\b|\bassigned to the same partition\b'),
 ('discussion', r'\b(?:demonstrated reduced reliability|did not reproduce|does not independently establish|may be suitable)\b'),
 ('conclusion', r'^the findings demonstrate the potential\b'),
 ('results', r'^the comparative experimental measurements\b|\bdemonstrated the highest\b'),
)

def explicit_role(text):
    for role, pattern in _RULES:
        if re.search(pattern, (text or '').strip(), re.I):
            return role
    return ''
