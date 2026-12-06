"""Long runtime receipts must survive native storage and transport boundaries."""
import copy
import json
import unittest
from unittest.mock import AsyncMock, patch

from animation_mcp.studio_adapter import read_preview_report


class ReportChunkTests(unittest.IsolatedAsyncioTestCase):
    def responses(self):
        report=dict(job_id='a'*32,source_hash='b'*64,revision=3,finished_at=42.5,status='complete',
                    samples=[dict(time=i/60,positions={'炎の手':['舞'*20,i,1]}) for i in range(2000)],
                    markers=[dict(name='VFX',value='炎')]*2)
        encoded=json.dumps(report,ensure_ascii=False,separators=(',',':'))
        chunks=[encoded[i:i+6000] for i in range(0,len(encoded),6000)]
        header={k:v for k,v in report.items() if k not in ('samples','markers')}
        header.update(report_chunks=len(chunks),report_bytes=len(encoded.encode('utf-8')),
                      sample_count=2000,marker_count=2)
        responses=[header]
        for start in range(0,len(chunks),2):
            responses.append({k:header[k] for k in ('job_id','source_hash','revision','finished_at')} | dict(
                chunks=[dict(index=i+1,payload=chunks[i]) for i in range(start,min(start+2,len(chunks)))]))
        return report,responses

    async def test_large_unicode_receipt_round_trips_without_sample_loss(self):
        report,responses=self.responses()
        self.assertGreater(responses[0]['report_bytes'],200000)
        fake=AsyncMock(side_effect=responses)
        with patch('animation_mcp.studio_adapter.studio_call',fake):
            result=await read_preview_report('studio','a'*32)
        self.assertEqual(result,report)
        self.assertEqual(fake.await_count,len(responses))

    async def test_missing_or_rebound_chunk_never_becomes_complete(self):
        for mode in ('binding','missing','bytes'):
            _,responses=self.responses()
            if mode=='binding': responses[1]['revision']=99
            elif mode=='missing': responses[1]['chunks'].pop()
            else: responses[0]['report_bytes']+=1
            with patch('animation_mcp.studio_adapter.studio_call',AsyncMock(side_effect=responses)):
                with self.assertRaises(RuntimeError): await read_preview_report('studio','a'*32)

    async def test_running_preview_returns_only_status_without_fetching_data(self):
        report=dict(job_id='a'*32,status='playing',sample_count=4)
        fake=AsyncMock(return_value=report)
        with patch('animation_mcp.studio_adapter.studio_call',fake):
            self.assertEqual(await read_preview_report('studio','a'*32),report)
        self.assertEqual(fake.await_count,1)


if __name__=='__main__':unittest.main()
