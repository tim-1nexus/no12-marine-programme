import unittest
import datetime as dt
import copy
import ep_pipeline as P

NOW=dt.datetime(2026,12,15,tzinfo=dt.timezone.utc)
def card(n):
 return f'<div class="item"><h4>Fri 18 December 2026 19:30</h4><a href="/events/event/show-{n}/"><h3>Show {n}</h3></a></div>'
def batch(n, more, total=2):
 return {'success':True,'data':{'page':n,'total':total,'has_more':more,'category':'','date':'','html':card(n)}}
class Source:
 def __init__(self, batches): self.batches=batches
 def get(self,url): return '<div id="event-browser" data-ajax-url="/wp-admin/admin-ajax.php"></div>'
 def listing_batch(self,url,page): return self.batches[page-1]
class Pagination(unittest.TestCase):
 def test_all_batches(self): self.assertEqual(len(P.collect_listing(Source([batch(1,True),batch(2,False)]),NOW)),2)
 def test_failures(self):
  base=[batch(1,True),batch(2,False)]
  for name in ['repeat','missing','changed_total','wrong_page','empty','failed','bad_card']:
   data=copy.deepcopy(base)
   if name=='repeat': data[1]['data']['html']=card(1)
   if name=='missing': data[0]['data']['has_more']=False
   if name=='changed_total': data[1]['data']['total']=3
   if name=='wrong_page': data[1]['data']['page']=1
   if name=='empty': data[0]['data']['html']=''
   if name=='failed': data[1]['success']=False
   if name=='bad_card': data[1]['data']['html']='<div class="item">Broken</div>'
   with self.subTest(name=name), self.assertRaises(ValueError): P.collect_listing(Source(data),NOW)
 def test_empty_programme(self):
  b=batch(1,False,0);b['data']['html']=''
  self.assertEqual(P.collect_listing(Source([b]),NOW),[])
