"""The answer flow that gathers its evidence first and then asks the model once, showing each checked claim as it is written.

service.py   one question from start to finish, and the chat's memory
shelf.py     facts, figures and settled disagreements kept ready in memory
gather.py    what is known before the model is asked: exact table answers, or the evidence for one call
situation.py something went wrong for the customer: facts from the model, the reply from code
identity.py  which NRE, NRO or FCNR product a source is about
prompt.py    the instructions and the evidence as text
gate.py      holds every sentence until its facts, citations and conditions are checked
offers.py    what to offer next
record.py    the log of each answer
"""
